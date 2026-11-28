"""Проверка прав владельца беседы, иерархии рангов и разрешений модерации."""

from __future__ import annotations

import time
from typing import Any

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError

from config import Config
from database.db import Database
from utils.constants import CREATOR_RANK_LEVEL, MEMBER_RANK_LEVEL

# Краткоживущий кэш Telegram-владельцев чатов: chat_id -> (owner_user_id, cached_at)
_CREATOR_CACHE: dict[int, tuple[int | None, float]] = {}
_CREATOR_CACHE_TTL = 300.0  # 5 минут


async def get_telegram_chat_creator_id(bot: Bot, db: Database, chat_id: int) -> int | None:
    """Определить Telegram ID реального Создателя (creator) беседы с кэшированием."""
    now = time.monotonic()
    cached = _CREATOR_CACHE.get(chat_id)
    if cached and (now - cached[1]) < _CREATOR_CACHE_TTL:
        return cached[0]

    creator_id: int | None = None
    try:
        admins = await bot.get_chat_administrators(chat_id)
        for admin in admins:
            if admin.status == ChatMemberStatus.CREATOR:
                creator_id = admin.user.id
                await db.upsert_user(
                    admin.user.id,
                    admin.user.username,
                    admin.user.first_name,
                    admin.user.last_name,
                    admin.user.full_name,
                )
                await db.ensure_chat(chat_id, owner_id=creator_id)
                break
    except TelegramAPIError:
        chat = await db.get_chat(chat_id)
        if chat and chat.get("owner_id"):
            creator_id = int(chat["owner_id"])

    _CREATOR_CACHE[chat_id] = (creator_id, now)
    return creator_id


async def is_chat_owner(
    bot: Bot, db: Database, config: Config, chat_id: int, user_id: int
) -> bool:
    """
    Проверить, является ли пользователь владельцем беседы / проекта.
    Ранг Создателя и Главная Админ-Панель доступны ТОЛЬКО владельцу!
    """
    if user_id in config.owner_ids:
        return True
    creator_id = await get_telegram_chat_creator_id(bot, db, chat_id)
    if creator_id is not None and user_id == creator_id:
        return True
    # Дополнительная точечная проверка на случай смены владельца
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        if member.status == ChatMemberStatus.CREATOR:
            _CREATOR_CACHE[chat_id] = (user_id, time.monotonic())
            await db.ensure_chat(chat_id, owner_id=user_id)
            return True
    except TelegramAPIError:
        pass
    return False


async def get_effective_rank_level(
    bot: Bot, db: Database, config: Config, chat_id: int, user_id: int
) -> int:
    """
    Получить фактический уровень ранга пользователя в беседе.
    Гарантия безопасности: уровень CREATOR_RANK_LEVEL (100) имеет ТОЛЬКО владелец!
    """
    if await is_chat_owner(bot, db, config, chat_id, user_id):
        return CREATOR_RANK_LEVEL

    member = await db.get_member(chat_id, user_id)
    if not member:
        return MEMBER_RANK_LEVEL

    level = int(member["rank_level"])
    # Жёсткая защита: никто кроме владельца не может иметь уровень Создателя
    if level >= CREATOR_RANK_LEVEL:
        return MEMBER_RANK_LEVEL
    return max(MEMBER_RANK_LEVEL, level)


async def get_effective_rank(
    bot: Bot, db: Database, config: Config, chat_id: int, user_id: int
) -> dict[str, Any]:
    """Получить полную запись ранга пользователя (название, эмодзи, права)."""
    level = await get_effective_rank_level(bot, db, config, chat_id, user_id)
    rank = await db.get_rank(chat_id, level)
    if rank is not None:
        return rank
    fallback = await db.get_rank(chat_id, MEMBER_RANK_LEVEL)
    return fallback or {
        "level": MEMBER_RANK_LEVEL,
        "name": "Участник",
        "emoji": "👤",
    }


async def has_permission(
    bot: Bot, db: Database, config: Config, chat_id: int, user_id: int, perm_key: str
) -> bool:
    """Проверить наличие конкретного права у пользователя в беседе."""
    if await is_chat_owner(bot, db, config, chat_id, user_id):
        return True
    rank = await get_effective_rank(bot, db, config, chat_id, user_id)
    return bool(rank.get(perm_key, 0))


async def can_act_on_target(
    bot: Bot,
    db: Database,
    config: Config,
    chat_id: int,
    actor_id: int,
    target_id: int,
) -> tuple[bool, str]:
    """
    Проверить иерархию рангов: модератор может воздействовать только на участников
    строго ниже себя по рангу. Создателя затронуть не может никто.
    """
    if actor_id == target_id:
        return False, "Нельзя применить это действие к самому себе."

    if bot.id == target_id:
        return False, "Нельзя применить это действие к боту."

    if await is_chat_owner(bot, db, config, chat_id, target_id):
        return False, "Нельзя применить это действие к владельцу беседы (Создателю)!"

    actor_level = await get_effective_rank_level(bot, db, config, chat_id, actor_id)
    target_level = await get_effective_rank_level(bot, db, config, chat_id, target_id)

    if actor_level <= target_level:
        return False, "Ваш ранг недостаточен: цель имеет такой же или более высокий ранг."

    return True, ""
