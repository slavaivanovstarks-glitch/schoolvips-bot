"""Автоматическая расшифровка голосовых сообщений в текстовый формат (управляется из админ-панели)."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from config import Config
from database.db import Database
from services.stt import transcribe_voice_ogg
from utils.formatting import esc

logger = logging.getLogger(__name__)
router = Router(name="voice")

MAX_VOICE_DURATION_SEC = 180  # Максимум 3 минуты на одно ГС


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    F.voice,
)
async def on_voice_message(message: Message, bot: Bot, db: Database, config: Config) -> None:
    """Автоматически расшифровать голосовое сообщение и отправить текст цитатой ответом на ГС."""
    if not message.voice or not message.from_user or message.from_user.is_bot:
        return

    chat = await db.ensure_chat(message.chat.id, title=message.chat.title or "")
    if not chat.get("voice_to_text_enabled", 1):
        return

    duration = int(message.voice.duration or 0)
    if duration > MAX_VOICE_DURATION_SEC:
        return

    ogg_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="sv_ogg_", suffix=".ogg", delete=False) as tf:
            ogg_path = Path(tf.name)

        await bot.download(message.voice, destination=ogg_path)
        transcript = await transcribe_voice_ogg(
            ogg_path,
            deepgram_api_key=config.deepgram_api_key,
            assemblyai_api_key=config.assemblyai_api_key,
            groq_api_key=config.groq_api_key,
            openai_api_key=config.openai_api_key,
        )
        if not transcript:
            logger.info("Голосовое в чате %s не распознано (тишина или ошибка STT).", message.chat.id)
            return

        # Оформление сворачиваемой цитатой прямо ответом на голосовое
        safe_text = esc(transcript[:3800])
        try:
            await message.reply(f"<blockquote expandable>{safe_text}</blockquote>")
        except TelegramAPIError:
            await message.reply(f"<blockquote>{safe_text}</blockquote>")
    except TelegramAPIError as exc:
        logger.warning("Не удалось отправить расшифровку ГС в чат %s: %s", message.chat.id, exc)
    except Exception as exc:
        logger.warning("Сбой при обработке голосового сообщения: %s", exc)
    finally:
        if ogg_path and ogg_path.exists():
            try:
                ogg_path.unlink()
            except OSError:
                pass
