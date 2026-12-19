"""Сервис логов администрации (отправка в лог-канал и в ЛС выбранным администраторам)."""

from __future__ import annotations

import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from database.db import Database
from utils.formatting import esc, format_datetime, format_duration_ru

logger = logging.getLogger(__name__)


async def _format_actor_line(
    db: Database, chat_id: int, user_id: int, fallback_name: str = ""
) -> str:
    """Форматировать участника в логе: ник (если задан) / имя + Telegram ID."""
    m = await db.get_member_with_user(chat_id, user_id)
    nick = (m.get("nickname") or "").strip()
    full_name = (m.get("full_name") or fallback_name or f"ID {user_id}").strip()
    uname = (m.get("username_display") or "").strip()

    parts: list[str] = []
    if nick:
        parts.append(f"<b>{esc(nick)}</b> ({esc(full_name)})")
    else:
        parts.append(f"<b>{esc(full_name)}</b>")
    if uname:
        parts.append(f"@{esc(uname)}")
    return f"{' '.join(parts)} [<code>{user_id}</code>]"


async def send_moderation_log(
    bot: Bot,
    db: Database,
    chat_id: int,
    *,
    admin_id: int,
    admin_name: str,
    target_id: int,
    target_name: str,
    action_label: str,
    duration_seconds: int | None = None,
    permanent: bool = False,
    reason: str = "",
) -> None:
    """
    Отправить запись лога модерации в настроенный лог-канал (chats.log_chat_id)
    и в личные сообщения всем выбранным администраторам (admin_log_recipients).
    """
    chat = await db.ensure_chat(chat_id)
    log_chat_id = chat.get("log_chat_id")
    dm_recipients = await db.list_admin_log_recipients(chat_id)

    if not log_chat_id and not dm_recipients:
        return

    chat_title = esc(chat.get("title") or f"Чат {chat_id}")
    if admin_id == 0:
        admin_str = "🤖 <b>Автомодерация бота</b> [<code>SYSTEM</code>]"
    else:
        admin_str = await _format_actor_line(db, chat_id, admin_id, admin_name)
    target_str = await _format_actor_line(db, chat_id, target_id, target_name)

    if permanent:
        term_str = "♾ Навсегда"
    elif duration_seconds is not None and duration_seconds > 0:
        term_str = format_duration_ru(duration_seconds)
    else:
        term_str = "—"

    reason_line = f"\n📝 <b>Причина:</b> {esc(reason)}" if reason.strip() else ""
    now_str = format_datetime(int(time.time()))

    text = (
        f"📋 <b>Лог администрации — SchoolVips</b>\n\n"
        f"💬 <b>Беседа:</b> {chat_title}\n"
        f"👮 <b>Админ:</b> {admin_str}\n"
        f"🎯 <b>Нарушитель:</b> {target_str}\n"
        f"⚖️ <b>Наказание:</b> {action_label}\n"
        f"⏱ <b>Срок:</b> {term_str}{reason_line}\n"
        f"🕒 <b>Время (МСК):</b> <code>{now_str}</code>"
    )

    targets: list[int] = []
    if log_chat_id:
        targets.append(int(log_chat_id))
    for uid in dm_recipients:
        if uid not in targets:
            targets.append(uid)

    for dest_id in targets:
        try:
            await bot.send_message(chat_id=dest_id, text=text, disable_web_page_preview=True)
        except TelegramAPIError as exc:
            logger.debug("Не удалось отправить лог в %s: %s", dest_id, exc)
