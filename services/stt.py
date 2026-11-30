"""Асинхронный сервис расшифровки голосовых сообщений Telegram (.ogg/Opus -> русский текст)."""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import wave
from pathlib import Path

import aiohttp

logger = logging.getLogger(__name__)

_CHUNK_SECONDS = 45


def _get_ffmpeg_binary() -> str | None:
    """Найти бинарник ffmpeg: сначала из встроенного wheel imageio-ffmpeg, затем системный PATH."""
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


def _convert_ogg_to_wav_pyav_sync(ogg_path: Path, wav_path: Path) -> bool:
    """Декодировать Telegram .ogg (Opus) в 16kHz mono 16-bit PCM .wav напрямую через PyAV (без системного ffmpeg)."""
    import av  # type: ignore[import-untyped]

    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    pcm_chunks: list[bytes] = []

    with av.open(str(ogg_path)) as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            return False
        for frame in container.decode(audio_stream):
            for out_frame in resampler.resample(frame):
                pcm_chunks.append(bytes(out_frame.planes[0]))
        for out_frame in resampler.resample(None):
            pcm_chunks.append(bytes(out_frame.planes[0]))

    raw_pcm = b"".join(pcm_chunks)
    if not raw_pcm:
        return False

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit PCM
        wf.setframerate(16000)
        wf.writeframes(raw_pcm)
    return wav_path.exists() and wav_path.stat().st_size > 44


async def _convert_ogg_to_wav(ogg_path: Path, wav_path: Path) -> bool:
    """Конвертировать Telegram .ogg (Opus) в 16kHz mono 16-bit PCM .wav (PyAV -> fallback ffmpeg)."""
    try:
        ok = await asyncio.to_thread(_convert_ogg_to_wav_pyav_sync, ogg_path, wav_path)
        if ok:
            return True
    except Exception as exc:
        logger.debug("PyAV конвертация не удалась, пробую системный ffmpeg: %s", exc)

    ffmpeg = _get_ffmpeg_binary()
    if not ffmpeg:
        logger.error("Не найден ни PyAV (av), ни системный ffmpeg для декодирования голосовых.")
        return False

    proc = await asyncio.create_subprocess_exec(
        ffmpeg,
        "-y",
        "-i",
        str(ogg_path),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.wait(), timeout=20.0)
    except asyncio.TimeoutError:
        proc.kill()
        return False
    return proc.returncode == 0 and wav_path.exists() and wav_path.stat().st_size > 44


def _recognize_wav_google_sync(wav_path: Path, language: str = "ru-RU") -> str | None:
    """Синхронное распознавание WAV (с нарезкой длинных ГС на чанки по 45 сек) через бесплатный Google STT."""
    import speech_recognition as sr  # type: ignore[import-untyped]

    recognizer = sr.Recognizer()
    parts: list[str] = []

    with wave.open(str(wav_path), "rb") as wf:
        framerate = wf.getframerate()
        total_frames = wf.getnframes()
        duration_sec = total_frames / float(framerate or 16000)

    if duration_sec <= _CHUNK_SECONDS + 5:
        with sr.AudioFile(str(wav_path)) as source:
            audio = recognizer.record(source)
        try:
            res = recognizer.recognize_google(audio, language=language)
            if res and res.strip():
                parts.append(res.strip())
        except (sr.UnknownValueError, sr.RequestError):
            pass
    else:
        offset = 0.0
        while offset < duration_sec:
            with sr.AudioFile(str(wav_path)) as source:
                audio = recognizer.record(source, offset=offset, duration=_CHUNK_SECONDS)
            try:
                res = recognizer.recognize_google(audio, language=language)
                if res and res.strip():
                    parts.append(res.strip())
            except (sr.UnknownValueError, sr.RequestError):
                pass
            offset += _CHUNK_SECONDS

    joined = " ".join(parts).strip()
    if not joined:
        return None
    # Аккуратно делаем первую букву заглавной
    return joined[0].upper() + joined[1:]


async def transcribe_voice_ogg(
    ogg_path: Path,
    groq_api_key: str = "",
    openai_api_key: str = "",
) -> str | None:
    """
    Расшифровать голосовое сообщение Telegram (.ogg) в русский текст.
    1. Если указан GROQ_API_KEY / OPENAI_API_KEY — использует Whisper (быстро и с пунктуацией).
    2. По умолчанию (без каких-либо ключей!) — конвертирует OGG->WAV через встроенный ffmpeg
       и распознаёт через бесплатный Google Speech Recognition (ru-RU).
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
            api_url="https://api.openai.com/v1/audio/transcriptions",
            api_key=openai_api_key,
            model="whisper-1",
        )
        if res:
            return res

    # Бесплатный режим из коробки (без API-ключей)
    wav_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="sv_voice_", suffix=".wav", delete=False) as tf:
            wav_path = Path(tf.name)
        converted = await _convert_ogg_to_wav(ogg_path, wav_path)
        if not converted:
            return None
        return await asyncio.to_thread(_recognize_wav_google_sync, wav_path, "ru-RU")
    except Exception as exc:
        logger.warning("Ошибка расшифровки голосового: %s", exc)
        return None
    finally:
        if wav_path and wav_path.exists():
            try:
                wav_path.unlink()
            except OSError:
                pass
