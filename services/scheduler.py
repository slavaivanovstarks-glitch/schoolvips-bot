"""Фоновый планировщик: автоснятие истёкших мутов/банов в БД и Telegram."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatPermissions

from database.db import Database

logger = logging.getLogger(__name__)

UNMUTE_FALLBACK_PERMISSIONS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
)


async def restore_user_chat_permissions(bot: Bot, chat_id: int, user_id: int) -> None:
    """Восстановить права отправки сообщений участнику согласно правам беседы."""
    perms = UNMUTE_FALLBACK_PERMISSIONS
    try:
        chat = await bot.get_chat(chat_id)
        if chat.permissions is not None:
            perms = chat.permissions
    except TelegramAPIError:
        pass

    await bot.restrict_chat_member(
        chat_id=chat_id,
        user_id=user_id,
        permissions=perms,
    )


async def punishment_expiration_worker(bot: Bot, db: Database, interval_seconds: int = 30) -> None:
    """Периодическая проверка истёкших мутов и временных банов."""
    logger.info("Фоновый планировщик наказаний запущен (интервал %d сек.).", interval_seconds)
    while True:
        try:
            expired = await db.get_expired_punishments()
            for item in expired:
                pid = int(item["id"])
                chat_id = int(item["chat_id"])
                user_id = int(item["user_id"])
                action = item["action"]

                try:
                    if action == "mute":
                        await restore_user_chat_permissions(bot, chat_id, user_id)
                    elif action == "ban":
                        await bot.unban_chat_member(
                            chat_id=chat_id,
                            user_id=user_id,
                            only_if_banned=True,
                        )
                except TelegramAPIError as exc:
                    logger.debug(
                        "Не удалось автоматически снять %s для %s в чате %s: %s",
                        action,
                        user_id,
                        chat_id,
                        exc,
                    )
                finally:
                    await db.mark_punishment_inactive(pid)
        except asyncio.CancelledError:
            logger.info("Фоновый планировщик наказаний остановлен.")
            raise
        except Exception as exc:
            logger.exception("Ошибка в планировщике наказаний: %s", exc)

        await asyncio.sleep(interval_seconds)
