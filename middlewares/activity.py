"""Middleware индексации пользователей, бесед и начисления активности."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message, TelegramObject

from database.db import Database
from utils.constants import ACHIEVEMENTS
from utils.formatting import MSK_TZ


class ActivityMiddleware(BaseMiddleware):
    """
    Автоматически регистрирует чаты и пользователей в SQLite,
    обновляет @username / имена и начисляет опыт + SV-коины за общение в группе.
    """

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message) and event.from_user and not event.from_user.is_bot:
            u = event.from_user
            await self.db.upsert_user(u.id, u.username, u.first_name, u.last_name, u.full_name)

            if event.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
                await self.db.ensure_chat(event.chat.id, title=event.chat.title or "")
                await self.db.record_message_activity(event.chat.id, u.id)
                now_msk = datetime.now(MSK_TZ)
                await self.db.record_hourly_stat(
                    event.chat.id,
                    now_msk.strftime("%Y-%m-%d"),
                    now_msk.hour,
                    messages_delta=1,
                )
                if 0 <= now_msk.hour < 5:
                    if await self.db.unlock_achievement(event.chat.id, u.id, "night_owl"):
                        ach = ACHIEVEMENTS.get("night_owl")
                        if ach:
                            if ach.reward_sv > 0:
                                await self.db.add_balance(event.chat.id, u.id, ach.reward_sv)
                            if ach.reward_xp > 0:
                                await self.db.add_xp(event.chat.id, u.id, ach.reward_xp)

        elif isinstance(event, CallbackQuery) and event.from_user and not event.from_user.is_bot:
            u = event.from_user
            await self.db.upsert_user(u.id, u.username, u.first_name, u.last_name, u.full_name)
            if event.message and event.message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
                await self.db.ensure_chat(
                    event.message.chat.id, title=event.message.chat.title or ""
                )
                await self.db.ensure_member(event.message.chat.id, u.id)

        return await handler(event, data)
