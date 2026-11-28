"""Разрешение цели команды в стиле Iris: ответ на сообщение, @username, text_mention или ID."""

from __future__ import annotations

from dataclasses import dataclass

from aiogram import Bot
from aiogram.enums import MessageEntityType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from database.db import Database


@dataclass(slots=True)
class TargetUser:
    user_id: int
    full_name: str
    username: str | None = None


async def resolve_target_user(
    message: Message,
    cmd_args: str,
    db: Database,
    bot: Bot,
) -> tuple[TargetUser | None, str]:
    """
    Определить целевого пользователя и оставшийся текст аргументов (срок/причина/текст).

    Порядок приоритета:
    1. Ответ на сообщение (reply_to_message) — аргументы целиком остаются нетронутыми.
    2. Сущность text_mention в начале аргументов.
    3. Первый токен аргументов: @username (поиск по базе участников) или числовой user_id.

    Возвращает: (TargetUser | None, remaining_args)
    """
    # 1. Ответ на сообщение
    if message.reply_to_message and message.reply_to_message.from_user:
        u = message.reply_to_message.from_user
        await db.upsert_user(u.id, u.username, u.first_name, u.last_name, u.full_name)
        return TargetUser(user_id=u.id, full_name=u.full_name, username=u.username), cmd_args.strip()

    stripped = cmd_args.strip()
    if not stripped:
        return None, ""

    # 2. text_mention (упоминание пользователя без @username)
    if message.entities and message.text:
        full_text = message.text
        args_start_idx = full_text.find(stripped)
        for entity in message.entities:
            if entity.type == MessageEntityType.TEXT_MENTION and entity.user:
                if args_start_idx != -1 and entity.offset <= args_start_idx + 2:
                    u = entity.user
                    await db.upsert_user(u.id, u.username, u.first_name, u.last_name, u.full_name)
                    mention_len = entity.length
                    after = full_text[entity.offset + mention_len:].strip()
                    return TargetUser(user_id=u.id, full_name=u.full_name, username=u.username), after

    # 3. Первый токен: @username, @ID, "@ ID" или числовой user_id
    parts = stripped.split(maxsplit=1)
    first = parts[0]
    rest = parts[1].strip() if len(parts) > 1 else ""

    # Поддержка формата "@ 123456789" (пробел после @)
    if first == "@" and rest:
        sub_parts = rest.split(maxsplit=1)
        first = "@" + sub_parts[0].lstrip("@")
        rest = sub_parts[1].strip() if len(sub_parts) > 1 else ""

    # Поддержка формата "@123456789" (если пользователь написал @ перед числовым ID)
    if first.startswith("@") and first[1:].isdigit() and len(first) >= 5:
        first = first[1:]

    if first.startswith("@") and len(first) > 1:
        user_row = await db.find_user_by_username(first)
        if user_row:
            return (
                TargetUser(
                    user_id=int(user_row["user_id"]),
                    full_name=user_row["full_name"] or f"@{first.lstrip('@')}",
                    username=user_row["username_display"],
                ),
                rest,
            )
        return None, stripped

    if first.isdigit() and len(first) >= 4:
        uid = int(first)
        user_row = await db.get_user(uid)
        if user_row:
            return (
                TargetUser(
                    user_id=uid,
                    full_name=user_row["full_name"] or f"ID {uid}",
                    username=user_row["username_display"],
                ),
                rest,
            )
        # Пробуем получить данные участника из Telegram API
        try:
            cm = await bot.get_chat_member(message.chat.id, uid)
            u = cm.user
            await db.upsert_user(u.id, u.username, u.first_name, u.last_name, u.full_name)
            return TargetUser(user_id=u.id, full_name=u.full_name, username=u.username), rest
        except TelegramAPIError:
            return TargetUser(user_id=uid, full_name=f"ID {uid}", username=None), rest

    return None, stripped
