"""Асинхронный сервис расшифровки голосовых сообщений Telegram (.ogg/Opus -> русский текст)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import shutil
import tempfile
from array import array
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlencode

import aiohttp

logger = logging.getLogger(__name__)

_CHUNK_SECONDS = 35
_SAMPLE_RATE = 16000
_BYTES_PER_SAMPLE = 2  # 16-bit mono signed PCM (s16le)
_GOOGLE_STT_ENDPOINT = "https://www.google.com/speech-api/v2/recognize"
_GOOGLE_STT_KEY = "AIzaSyBOti4mM-6x9WDnZIjIeyEU21OpBXqWBgw"


def _get_ffmpeg_binary() -> str | None:
    """Найти бинарник ffmpeg: сначала из imageio-ffmpeg (если установлен), затем системный PATH."""
    try:
        import imageio_ffmpeg  # type: ignore[import-untyped]

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe:
            return exe
    except Exception:
        pass
    return shutil.which("ffmpeg")


_WHISPER_HALLUCINATION_PHRASES = (
    "субтитры создавал",
    "субтитры делал",
    "субтитры подогнал",
    "продолжение следует",
    "спасибо за просмотр",
    "подписывайтесь на канал",
    "редактор субтитров",
    "корректор",
)


def _clean_whisper_segments(data: dict) -> str | None:
    """Извлечь текст из verbose_json ответа Whisper, отфильтровав тишину и типичные галлюцинации."""
    segments = data.get("segments")
    if isinstance(segments, list) and segments:
        kept: list[str] = []
        for seg in segments:
            seg_text = (seg.get("text") or "").strip()
            if not seg_text:
                continue
            no_speech = float(seg.get("no_speech_prob", 0.0) or 0.0)
            low = seg_text.lower()
            if no_speech > 0.85 and len(seg_text) < 40:
                continue
            if any(h in low for h in _WHISPER_HALLUCINATION_PHRASES):
                continue
            kept.append(seg_text)
        joined = " ".join(kept).strip()
        if joined:
            return joined

    text = (data.get("text") or "").strip()
    if not text:
        return None
    if any(h in text.lower() for h in _WHISPER_HALLUCINATION_PHRASES) and len(text) < 60:
        return None
    return text


def parse_deepgram_response(data: dict) -> str | None:
    """Извлечь расшифрованный текст с пунктуацией из ответа Deepgram /v1/listen."""
    try:
        channels = data.get("results", {}).get("channels") or []
        if not channels:
            return None
        alts = channels[0].get("alternatives") or []
        if not alts:
            return None
        text = (alts[0].get("transcript") or "").strip()
        return text or None
    except Exception:
        return None


async def _transcribe_via_deepgram(
    ogg_path: Path, api_key: str, timeout_sec: float = 25.0
) -> str | None:
    """
    Распознать .ogg напрямую через Deepgram Nova-3 (с запасным переключением на Nova-2).
    Поддерживает русский язык, автоматическую пунктуацию (smart_format + punctuate) и OGG/Opus напрямую!
    """
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    headers = {
        "Authorization": f"Token {api_key}",
        "Content-Type": "audio/ogg",
    }
    try:
        audio_bytes = ogg_path.read_bytes()
    except OSError as exc:
        logger.warning("Не удалось прочитать OGG для Deepgram: %s", exc)
        return None

    async with aiohttp.ClientSession(timeout=timeout) as session:
        for model in ("nova-3", "nova-2"):
            url = (
                f"https://api.deepgram.com/v1/listen"
                f"?model={model}&language=ru&smart_format=true&punctuate=true"
            )
            try:
                async with session.post(url, headers=headers, data=audio_bytes) as resp:
                    if resp.status != 200:
                        err_body = (await resp.text())[:300]
                        logger.warning(
                            "Deepgram (%s) вернул статус %s: %s", model, resp.status, err_body
                        )
                        continue
                    data = await resp.json()
                    text = parse_deepgram_response(data)
                    if text:
                        return text
                    return None  # Тишина / речь не распознана — нет смысла слать в другую модель
            except Exception as exc:
                logger.warning("Ошибка Deepgram (%s): %s", model, exc)
                continue
    return None


async def _transcribe_via_assemblyai(
    ogg_path: Path, api_key: str, timeout_sec: float = 35.0
) -> str | None:
    """Распознать .ogg напрямую через AssemblyAI REST v2 (русский + полная пунктуация)."""
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    headers = {"Authorization": api_key}
    try:
        audio_bytes = ogg_path.read_bytes()
        async with aiohttp.ClientSession(timeout=timeout) as session:
            # 1. Загрузка файла .ogg
            async with session.post(
                "https://api.assemblyai.com/v2/upload",
                headers={**headers, "Content-Type": "application/octet-stream"},
                data=audio_bytes,
            ) as up_resp:
                if up_resp.status != 200:
                    logger.warning("AssemblyAI upload статус %s: %s", up_resp.status, (await up_resp.text())[:200])
                    return None
                upload_url = (await up_resp.json()).get("upload_url")
                if not upload_url:
                    return None

            # 2. Создание задачи распознавания (русский + автоматическая пунктуация)
            payload = {
                "audio_url": upload_url,
                "language_code": "ru",
                "punctuate": True,
                "format_text": True,
            }
            async with session.post(
                "https://api.assemblyai.com/v2/transcript",
                headers={**headers, "Content-Type": "application/json"},
                json=payload,
            ) as tr_resp:
                if tr_resp.status != 200:
                    logger.warning("AssemblyAI transcript статус %s: %s", tr_resp.status, (await tr_resp.text())[:200])
                    return None
                tid = (await tr_resp.json()).get("id")
                if not tid:
                    return None

            # 3. Ожидание результата (обычно 1–3 сек. для коротких ГС)
            poll_url = f"https://api.assemblyai.com/v2/transcript/{tid}"
            for _ in range(40):
                await asyncio.sleep(0.7)
                async with session.get(poll_url, headers=headers) as p_resp:
                    if p_resp.status != 200:
                        continue
                    pdata = await p_resp.json()
                    status = pdata.get("status")
                    if status == "completed":
                        text = (pdata.get("text") or "").strip()
                        return text or None
                    if status == "error":
                        logger.warning("AssemblyAI ошибка: %s", pdata.get("error"))
                        return None
    except Exception as exc:
        logger.warning("Ошибка AssemblyAI: %s", exc)
    return None


async def _transcribe_via_whisper_api(
    ogg_path: Path, api_url: str, api_key: str, model: str, timeout_sec: float = 25.0
) -> str | None:
    """Распознать .ogg напрямую через OpenAI-совместимый Whisper API (Groq / OpenAI) со знаками препинания."""
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        with open(ogg_path, "rb") as f:
            audio_bytes = f.read()
        form = aiohttp.FormData()
        form.add_field("file", audio_bytes, filename="voice.ogg", content_type="audio/ogg")
        form.add_field("model", model)
        form.add_field("language", "ru")
        form.add_field("temperature", "0")
        form.add_field("response_format", "verbose_json")
        form.add_field(
            "prompt",
            "Привет, как дела? Обычное голосовое сообщение из беседы со знаками препинания.",
        )

        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(api_url, headers=headers, data=form) as resp:
                if resp.status != 200:
                    err_body = (await resp.text())[:300]
                    logger.warning("Whisper API (%s) вернул статус %s: %s", model, resp.status, err_body)
                    return None
                data = await resp.json()
                return _clean_whisper_segments(data)
    except Exception as exc:
        logger.warning("Ошибка Whisper API (%s): %s", model, exc)
        return None


def _preprocess_pcm_16k(raw_pcm: bytes, sample_rate: int = _SAMPLE_RATE) -> bytes:
    """
    Аккуратно подготовить 16-bit mono PCM к распознаванию:
    1. Мягко нормализовать громкость тихих записей (чтобы тихие слова не терялись).
    2. Обрезать только длинную начальную/конечную тишину (> 1 сек), оставляя щедрый буфер
       (500 мс в начале и 800 мс в конце), чтобы не срезать ни первый, ни последний слог.
    """
    n_bytes = (len(raw_pcm) // _BYTES_PER_SAMPLE) * _BYTES_PER_SAMPLE
    if n_bytes < sample_rate // 10 * _BYTES_PER_SAMPLE:
        return raw_pcm[:n_bytes]

    samples = array("h")
    samples.frombytes(raw_pcm[:n_bytes])
    total = len(samples)
    if total == 0:
        return b""

    peak = max(abs(min(samples)), abs(max(samples)))
    if peak < 80:
        return raw_pcm[:n_bytes]

    # 1. Сначала мягко нормализуем громкость (целевой пик ~26000, усиление не более 8x)
    if peak < 22000:
        gain = min(8.0, 26000.0 / float(peak))
        if gain > 1.15:
            for idx, val in enumerate(samples):
                scaled = int(round(val * gain))
                if scaled > 32767:
                    scaled = 32767
                elif scaled < -32768:
                    scaled = -32768
                samples[idx] = scaled

    # 2. Ищем границы речи по окнам 50 мс и обрезаем только длинную тишину
    win = max(1, sample_rate // 20)  # 800 сэмплов = 50 мс
    rms_list: list[float] = []
    for i in range(0, total, win):
        seg = samples[i : i + win]
        if not seg:
            continue
        mean_sq = sum(s * s for s in seg) / len(seg)
        rms_list.append(math.sqrt(mean_sq))

    if rms_list:
        max_rms = max(rms_list)
        sorted_rms = sorted(rms_list)
        noise_floor = sorted_rms[max(0, len(sorted_rms) // 5)]
        threshold = max(120.0, noise_floor * 1.8, max_rms * 0.035)
        active = [idx for idx, val in enumerate(rms_list) if val >= threshold]
        if active:
            # 500 мс запаса до речи и 800 мс запаса после речи — ни один слог не обрежется!
            first_w = max(0, active[0] - 10)
            last_w = min(len(rms_list) - 1, active[-1] + 16)
            start_idx = first_w * win
            end_idx = min(total, (last_w + 1) * win)
            if (end_idx - start_idx) >= sample_rate // 4:
                samples = samples[start_idx:end_idx]

    # Добавляем небольшой мягкий отступ тишины (200 мс в начале и 500 мс в конце),
    # чтобы Google STT никогда не обрезал самое последнее слово при резком конце записи!
    lead_pad = bytes(int(sample_rate * 0.2) * _BYTES_PER_SAMPLE)
    tail_pad = bytes(int(sample_rate * 0.5) * _BYTES_PER_SAMPLE)
    return lead_pad + samples.tobytes() + tail_pad


def _encode_pcm_to_flac_pyav(raw_pcm: bytes, sample_rate: int = _SAMPLE_RATE) -> bytes:
    """
    Закодировать 16-bit mono PCM в корректный FLAC в памяти через PyAV
    с точными временными метками (pts) и размером фрейма кодека.
    """
    import av  # type: ignore[import-untyped]

    n_bytes = (len(raw_pcm) // _BYTES_PER_SAMPLE) * _BYTES_PER_SAMPLE
    if n_bytes <= 0:
        return b""

    buf = io.BytesIO()
    with av.open(buf, mode="w", format="flac") as out_container:
        out_stream = out_container.add_stream("flac", rate=sample_rate)
        out_stream.layout = "mono"
        out_stream.time_base = Fraction(1, sample_rate)

        # Кодируем фреймами по 4096 сэмплов с последовательным pts
        frame_samples = 4096
        step_bytes = frame_samples * _BYTES_PER_SAMPLE
        pts = 0
        for offset in range(0, n_bytes, step_bytes):
            chunk = raw_pcm[offset : offset + step_bytes]
            samples = len(chunk) // _BYTES_PER_SAMPLE
            if samples <= 0:
                continue
            frame = av.AudioFrame(format="s16", layout="mono", samples=samples)
            frame.sample_rate = sample_rate
            frame.time_base = Fraction(1, sample_rate)
            frame.pts = pts
            # Записываем ровно samples * 2 байт (plane.buffer_size может быть больше из-за SIMD-выравнивания)
            frame.planes[0].update(chunk[: samples * _BYTES_PER_SAMPLE])
            pts += samples
            for packet in out_stream.encode(frame):
                out_container.mux(packet)
        for packet in out_stream.encode(None):
            out_container.mux(packet)

    return buf.getvalue()


def _ogg_to_flac_chunks_pyav_sync(ogg_path: Path) -> list[bytes]:
    """Декодировать Telegram .ogg (Opus) в чистый 16 kHz mono PCM (БЕЗ padding!) и сжать в FLAC."""
    import av  # type: ignore[import-untyped]

    resampler = av.AudioResampler(format="s16", layout="mono", rate=_SAMPLE_RATE)
    pcm_parts: list[bytes] = []

    with av.open(str(ogg_path)) as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            return []
        for frame in container.decode(audio_stream):
            for out_frame in resampler.resample(frame):
                # ВАЖНО: planes[0] содержит SIMD-выравнивание (linesize > samples * 2)!
                # Берём строго out_frame.samples * 2 байт, иначе между каждыми 20мс вставляется мусор!
                valid_bytes = out_frame.samples * _BYTES_PER_SAMPLE
                if valid_bytes > 0:
                    pcm_parts.append(bytes(out_frame.planes[0])[:valid_bytes])
        for out_frame in resampler.resample(None):
            valid_bytes = out_frame.samples * _BYTES_PER_SAMPLE
            if valid_bytes > 0:
                pcm_parts.append(bytes(out_frame.planes[0])[:valid_bytes])

    raw_pcm = b"".join(pcm_parts)
    if not raw_pcm:
        return []

    raw_pcm = _preprocess_pcm_16k(raw_pcm, _SAMPLE_RATE)
    if not raw_pcm:
        return []

    chunk_bytes = _CHUNK_SECONDS * _SAMPLE_RATE * _BYTES_PER_SAMPLE
    flac_chunks: list[bytes] = []
    for offset in range(0, len(raw_pcm), chunk_bytes):
        part = raw_pcm[offset : offset + chunk_bytes]
        if len(part) < _SAMPLE_RATE // 10 * _BYTES_PER_SAMPLE:
            continue
        flac_data = _encode_pcm_to_flac_pyav(part, _SAMPLE_RATE)
        if flac_data:
            flac_chunks.append(flac_data)
    return flac_chunks


async def _ogg_to_flac_chunks_ffmpeg(ogg_path: Path) -> list[bytes]:
    """Запасной вариант: конвертация .ogg -> .flac через системный ffmpeg (если нет PyAV)."""
    ffmpeg = _get_ffmpeg_binary()
    if not ffmpeg:
        return []

    flac_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="sv_voice_", suffix=".flac", delete=False) as tf:
            flac_path = Path(tf.name)
        proc = await asyncio.create_subprocess_exec(
            ffmpeg,
            "-y",
            "-i",
            str(ogg_path),
            "-ar",
            str(_SAMPLE_RATE),
            "-ac",
            "1",
            "-c:a",
            "flac",
            str(flac_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(proc.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            proc.kill()
            return []
        if proc.returncode != 0 or not flac_path.exists():
            return []
        data = flac_path.read_bytes()
        return [data] if data else []
    finally:
        if flac_path and flac_path.exists():
            try:
                flac_path.unlink()
            except OSError:
                pass


def parse_google_stt_response(raw_text: str) -> str | None:
    """
    Разобрать полный NDJSON-ответ Google Speech API v2.
    Собирает ВСЕ финальные сегменты речи (по result_index), не обрывая текст на первом слове!
    """
    by_index: dict[int, str] = {}
    fallback_idx = 0

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        results = obj.get("result")
        if not results:
            continue
        base_idx = int(obj.get("result_index", fallback_idx))
        for offset, item in enumerate(results):
            alts = item.get("alternative") or []
            if not alts:
                continue
            # alts[0] — приоритетная гипотеза Google; выбираем её, либо с наибольшей confidence, если указана
            best = alts[0]
            if any("confidence" in a for a in alts):
                best = max(alts, key=lambda a: float(a.get("confidence", -1.0)))
            transcript = (best.get("transcript") or "").strip()
            if transcript:
                idx = base_idx + offset
                by_index[idx] = transcript
                fallback_idx = max(fallback_idx, idx + 1)

    if not by_index:
        return None
    ordered = [by_index[k] for k in sorted(by_index)]
    return " ".join(ordered).strip() or None


async def _recognize_flac_chunk_google(
    session: aiohttp.ClientSession, flac_bytes: bytes, language: str = "ru-RU"
) -> str | None:
    """Асинхронно отправить FLAC-чанк в Google Speech API v2 (без внешнего бинарника flac)."""
    params = urlencode(
        {
            "client": "chromium",
            "lang": language,
            "key": _GOOGLE_STT_KEY,
            "pFilter": 0,
        }
    )
    url = f"{_GOOGLE_STT_ENDPOINT}?{params}"
    headers = {"Content-Type": f"audio/x-flac; rate={_SAMPLE_RATE}"}
    try:
        async with session.post(url, data=flac_bytes, headers=headers) as resp:
            body = await resp.text()
            if resp.status != 200:
                logger.warning("Google STT вернул HTTP %s: %s", resp.status, body[:200])
                return None
            return parse_google_stt_response(body)
    except Exception as exc:
        logger.warning("Ошибка сетевого запроса к Google STT: %s", exc)
        return None


async def transcribe_voice_ogg(
    ogg_path: Path,
    deepgram_api_key: str = "",
    assemblyai_api_key: str = "",
    groq_api_key: str = "",
    openai_api_key: str = "",
) -> str | None:
    """
    Расшифровать голосовое сообщение Telegram (.ogg/Opus) в русский текст.
    Приоритет движков (с автоматическим откатом на встроенный бесплатный Google STT):
    1. DEEPGRAM_API_KEY (Deepgram Nova-3 / Nova-2 — полная пунктуация, $200 бесплатный баланс)
    2. ASSEMBLYAI_API_KEY (AssemblyAI — полная пунктуация, $50 бесплатный баланс)
    3. GROQ_API_KEY / OPENAI_API_KEY (Whisper API)
    4. Встроенный бесплатный Google STT (PyAV OGG -> FLAC в памяти, без API-ключей).
    """
    if deepgram_api_key:
        res = await _transcribe_via_deepgram(ogg_path, deepgram_api_key)
        if res:
            return res

    if assemblyai_api_key:
        res = await _transcribe_via_assemblyai(ogg_path, assemblyai_api_key)
        if res:
            return res

    if groq_api_key:
        res = await _transcribe_via_whisper_api(
            ogg_path,
            api_url="https://api.groq.com/openai/v1/audio/transcriptions",
            api_key=groq_api_key,
            model="whisper-large-v3-turbo",
        )
        if res:
            return res

    if openai_api_key:
        res = await _transcribe_via_whisper_api(
            ogg_path,
            api_url="https://api.openai.com/openai/v1/audio/transcriptions",
            api_key=openai_api_key,
            model="whisper-1",
        )
        if res:
            return res

    flac_chunks: list[bytes] = []
    try:
        flac_chunks = await asyncio.to_thread(_ogg_to_flac_chunks_pyav_sync, ogg_path)
    except Exception as exc:
        logger.warning("PyAV не смог декодировать голосовое (%s), пробую ffmpeg...", exc)

    if not flac_chunks:
        flac_chunks = await _ogg_to_flac_chunks_ffmpeg(ogg_path)

    if not flac_chunks:
        logger.error(
            "Не удалось декодировать голосовое сообщение: убедитесь, что установлен пакет 'av' "
            "(из requirements.txt) или системный ffmpeg."
        )
        return None

    parts: list[str] = []
    timeout = aiohttp.ClientTimeout(total=25.0)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for chunk in flac_chunks:
            text = await _recognize_flac_chunk_google(session, chunk, language="ru-RU")
            if text:
                parts.append(text)

    joined = " ".join(parts).strip()
    if not joined:
        return None
    return joined[0].upper() + joined[1:]
