"""Фоновый планировщик: автоснятие истёкших мутов/банов в БД и Telegram."""

from __future__ import annotations

import asyncio
import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatPermissions

from database.db import Database
from utils.constants import CHILD_DECAY_PER_HOUR
from utils.formatting import esc, user_mention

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
        if chat.permissions is not None and chat.permissions.can_send_messages is True:
            perms = chat.permissions
    except TelegramAPIError:
        pass

    await bot.restrict_chat_member(
        chat_id=chat_id,
        user_id=user_id,
        permissions=perms,
        use_independent_chat_permissions=True,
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


async def apply_child_decay(db: Database, child: dict, now_ts: int | None = None) -> tuple[dict, bool, bool]:
    """
    Пересчитать сытость и прогулку ребёнка по прошедшему времени.
    Возвращает: (updated_child, died, just_crossed_low_warning).
    """
    now = now_ts or int(time.time())
    last_decay = int(child["last_decay_at"])
    elapsed = max(0, now - last_decay)
    # 1 единица спадает каждые (3600 / CHILD_DECAY_PER_HOUR) секунд (при 4/час -> каждые 15 минут)
    step_sec = max(60, int(3600 / max(1, CHILD_DECAY_PER_HOUR)))
    loss = elapsed // step_sec
    if loss <= 0:
        return child, False, False

    new_satiety = max(0, int(child["satiety"]) - loss)
    new_happiness = max(0, int(child["happiness"]) - loss)
    new_last_decay = last_decay + loss * step_sec

    died = new_satiety <= 0 or new_happiness <= 0
    if died:
        await db.delete_child(int(child["id"]))
        child_copy = dict(child)
        child_copy["satiety"] = new_satiety
        child_copy["happiness"] = new_happiness
        return child_copy, True, False

    was_warned = bool(child.get("warned_low", 0))
    need_warn = (new_satiety <= 25 or new_happiness <= 25) and not was_warned
    warned_flag = 1 if (was_warned or need_warn) else 0

    await db.update_child(
        int(child["id"]),
        satiety=new_satiety,
        happiness=new_happiness,
        last_decay_at=new_last_decay,
        warned_low=warned_flag,
    )
    updated = dict(child)
    updated["satiety"] = new_satiety
    updated["happiness"] = new_happiness
    updated["last_decay_at"] = new_last_decay
    updated["warned_low"] = warned_flag
    return updated, False, need_warn


async def children_care_worker(bot: Bot, db: Database, interval_seconds: int = 300) -> None:
    """Фоновый мониторинг состояния детей: снижение сытости/прогулки, предупреждения и гибель без ухода."""
    logger.info("Фоновый планировщик ухода за детьми запущен (интервал %d сек.).", interval_seconds)
    while True:
        try:
            children = await db.list_all_children_with_parents()
            now = int(time.time())
            for child in children:
                updated, died, need_warn = await apply_child_decay(db, child, now_ts=now)
                chat_id = int(child["chat_id"])
                p1 = user_mention(int(child["user1_id"]), child.get("user1_name"))
                p2 = user_mention(int(child["user2_id"]), child.get("user2_name"))
                cname = esc(child["name"])

                if died:
                    try:
                        await bot.send_message(
                            chat_id=chat_id,
                            text=(
                                f"🕯 <b>Печальная новость в беседе...</b>\n\n"
                                f"Из-за того, что родители ({p1} и {p2}) забыли кормить и выгуливать "
                                f"своего ребёнка <b>{cname}</b>, малыш погиб и исчез.\n\n"
                                f"<i>В следующий раз не забывайте заботиться о ребёнке через <code>!ребёнок</code>!</i>"
                            ),
                        )
                    except TelegramAPIError:
                        pass
                elif need_warn:
                    try:
                        await bot.send_message(
                            chat_id=chat_id,
                            text=(
                                f"⚠️ <b>Внимание родителям!</b> {p1} и {p2}!\n\n"
                                f"Ваш ребёнок <b>{cname}</b> нуждается в заботе!\n"
                                f"🍼 Сытость: <b>{updated['satiety']}%</b> • "
                                f"🧸 Прогулка: <b>{updated['happiness']}%</b>\n\n"
                                f"Срочно покормите и выгуляйте его через <code>!ребёнок</code>, иначе он не выживет!"
                            ),
                        )
                    except TelegramAPIError:
                        pass
        except asyncio.CancelledError:
            logger.info("Фоновый планировщик ухода за детьми остановлен.")
            raise
        except Exception as exc:
            logger.exception("Ошибка в планировщике детей: %s", exc)

        await asyncio.sleep(interval_seconds)
