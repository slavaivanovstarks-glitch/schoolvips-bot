"""Асинхронный сервис расшифровки голосовых сообщений Telegram (.ogg/Opus -> русский текст)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlencode

import aiohttp

logger = logging.getLogger(__name__)

_CHUNK_SECONDS = 45
_SAMPLE_RATE = 16000
_BYTES_PER_SAMPLE = 2  # 16-bit mono PCM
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


async def _transcribe_via_whisper_api(
    ogg_path: Path, api_url: str, api_key: str, model: str, timeout_sec: float = 25.0
) -> str | None:
    """Распознать .ogg напрямую через OpenAI-совместимый Whisper API (Groq / OpenAI)."""
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        with open(ogg_path, "rb") as f:
            audio_bytes = f.read()
        form = aiohttp.FormData()
        form.add_field("file", audio_bytes, filename="voice.ogg", content_type="audio/ogg")
        form.add_field("model", model)
        form.add_field("language", "ru")

        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(api_url, headers=headers, data=form) as resp:
                if resp.status != 200:
                    logger.warning("Whisper API (%s) вернул статус %s", model, resp.status)
                    return None
                data = await resp.json()
                text = (data.get("text") or "").strip()
                return text or None
    except Exception as exc:
        logger.warning("Ошибка Whisper API (%s): %s", model, exc)
        return None


def _encode_pcm_to_flac_pyav(raw_pcm: bytes, sample_rate: int = _SAMPLE_RATE) -> bytes:
    """Закодировать 16-bit mono PCM в FLAC в памяти через PyAV (без внешнего бинарника flac!)."""
    import av  # type: ignore[import-untyped]

    num_samples = len(raw_pcm) // _BYTES_PER_SAMPLE
    if num_samples <= 0:
        return b""

    buf = io.BytesIO()
    with av.open(buf, mode="w", format="flac") as out_container:
        out_stream = out_container.add_stream("flac", rate=sample_rate)
        out_stream.layout = "mono"

        # Подаём PCM блоками по 16000 сэмплов (1 сек) для стабильной кодировки в FLAC
        step_bytes = sample_rate * _BYTES_PER_SAMPLE
        for offset in range(0, len(raw_pcm), step_bytes):
            chunk = raw_pcm[offset : offset + step_bytes]
            samples = len(chunk) // _BYTES_PER_SAMPLE
            if samples <= 0:
                continue
            frame = av.AudioFrame(format="s16", layout="mono", samples=samples)
            frame.sample_rate = sample_rate
            frame.planes[0].update(chunk[: samples * _BYTES_PER_SAMPLE])
            for packet in out_stream.encode(frame):
                out_container.mux(packet)
        for packet in out_stream.encode(None):
            out_container.mux(packet)

    return buf.getvalue()


def _ogg_to_flac_chunks_pyav_sync(ogg_path: Path) -> list[bytes]:
    """Декодировать Telegram .ogg (Opus) в чанки FLAC (16 kHz mono) напрямую через PyAV."""
    import av  # type: ignore[import-untyped]

    resampler = av.AudioResampler(format="s16", layout="mono", rate=_SAMPLE_RATE)
    pcm_parts: list[bytes] = []

    with av.open(str(ogg_path)) as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            return []
        for frame in container.decode(audio_stream):
            for out_frame in resampler.resample(frame):
                pcm_parts.append(bytes(out_frame.planes[0]))
        for out_frame in resampler.resample(None):
            pcm_parts.append(bytes(out_frame.planes[0]))

    raw_pcm = b"".join(pcm_parts)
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
    """Разобрать NDJSON-ответ Google Speech API v2 и вернуть лучший распознанный текст."""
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
        for item in results:
            alts = item.get("alternative") or []
            if alts:
                best = max(alts, key=lambda a: float(a.get("confidence", 0.0)))
                transcript = (best.get("transcript") or "").strip()
                if transcript:
                    return transcript
    return None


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
    groq_api_key: str = "",
    openai_api_key: str = "",
) -> str | None:
    """
    Расшифровать голосовое сообщение Telegram (.ogg/Opus) в русский текст.
    1. Если указан GROQ_API_KEY / OPENAI_API_KEY — использует Whisper API.
    2. По умолчанию (без API-ключей и без внешних бинарников flac/ffmpeg!) —
       декодирует OGG -> FLAC в памяти через PyAV (или fallback ffmpeg) и
       распознаёт через асинхронный Google STT (ru-RU).
    """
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
