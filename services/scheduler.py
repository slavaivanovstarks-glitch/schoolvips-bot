"""Фоновый планировщик: автоснятие истёкших мутов/банов в БД и Telegram."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import ChatPermissions, FSInputFile

from database.db import Database
from utils.constants import (
    BIRTHDAY_BONUS_SV,
    BIRTHDAY_BONUS_XP,
    CHILD_DECAY_PER_HOUR,
    DEFAULT_NEW_YEAR_PHOTO_REL,
    DEFAULT_NEW_YEAR_TEXT,
)
from utils.formatting import MSK_TZ, esc, format_coins, user_mention

logger = logging.getLogger(__name__)

DEFAULT_NEW_YEAR_PHOTO_PATH = Path(__file__).resolve().parent.parent / DEFAULT_NEW_YEAR_PHOTO_REL
_NEW_YEAR_MENTION_BATCH_SIZE = 5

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


async def process_due_birthdays_once(
    bot: Bot, db: Database, now_msk: datetime | None = None
) -> int:
    """Поздравить всех именинников на текущую дату (МСК). Возвращает число поздравленных."""
    now = now_msk or datetime.now(MSK_TZ)
    due = await db.list_due_birthdays_today(now.day, now.month, now.year)
    greeted = 0
    for row in due:
        chat_id = int(row["chat_id"])
        uid = int(row["user_id"])
        uname = (row.get("full_name") or row.get("nickname") or f"ID {uid}").strip()

        # Помечаем год ДО отправки, чтобы при перезапуске не было повторного поздравления
        await db.set_member_fields(chat_id, uid, last_bday_greet_year=now.year)
        if BIRTHDAY_BONUS_SV > 0:
            await db.add_balance(chat_id, uid, BIRTHDAY_BONUS_SV)
        if BIRTHDAY_BONUS_XP > 0:
            await db.add_xp(chat_id, uid, BIRTHDAY_BONUS_XP)

        try:
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"🎉🎂 <b>С ДНЁМ РОЖДЕНИЯ, {user_mention(uid, uname)}!</b> 🎂🎉\n\n"
                    f"Вся команда и участники проекта <b>SchoolVips</b> поздравляют тебя с праздником!\n"
                    f"Желаем ярких побед на JB, отличного настроения и крутого настроения каждый день!\n\n"
                    f"🎁 Подарок от бота: <b>+{format_coins(BIRTHDAY_BONUS_SV)}</b> и <b>+{BIRTHDAY_BONUS_XP} XP</b>!"
                ),
            )
        except TelegramAPIError as exc:
            logger.debug("Не удалось отправить поздравление с ДР в чат %s: %s", chat_id, exc)
        greeted += 1
    return greeted


async def birthday_greeting_worker(
    bot: Bot, db: Database, interval_seconds: int = 1800
) -> None:
    """Фоновый планировщик поздравлений с днём рождения по московскому времени (МСК)."""
    logger.info("Фоновый планировщик дней рождения запущен (интервал %d сек.).", interval_seconds)
    while True:
        try:
            await process_due_birthdays_once(bot, db)
        except asyncio.CancelledError:
            logger.info("Фоновый планировщик дней рождения остановлен.")
            raise
        except Exception as exc:
            logger.exception("Ошибка в планировщике дней рождения: %s", exc)

        await asyncio.sleep(interval_seconds)


# ==============================================================================
# Новогоднее поздравление (ровно 1 января в 00:00 МСК с упоминанием всех участников)
# ==============================================================================
def format_new_year_text_html(raw_text: str) -> str:
    """Аккуратно оформить текст поздравления в HTML, выделив первую строку жирным."""
    cleaned = raw_text.strip()
    if not cleaned:
        cleaned = DEFAULT_NEW_YEAR_TEXT
    if "\n" in cleaned:
        first, rest = cleaned.split("\n", 1)
        return f"🎄 <b>{esc(first.strip())}</b>\n{esc(rest)}"
    return f"🎄 <b>{esc(cleaned)}</b>"


def resolve_new_year_photo(chat: dict) -> str | FSInputFile | None:
    """Вернуть открытку чата: свою (file_id), стандартную (assets/new_year_default.jpg) или None."""
    photo_id = chat.get("new_year_photo_id")
    if photo_id == "none":
        return None
    if isinstance(photo_id, str) and photo_id.strip():
        return photo_id.strip()
    if DEFAULT_NEW_YEAR_PHOTO_PATH.exists():
        return FSInputFile(str(DEFAULT_NEW_YEAR_PHOTO_PATH))
    return None


def calc_new_year_sleep_seconds(now_msk: datetime) -> float:
    """Рассчитать точное время сна до 00:00:00 МСК 1 января (субсекундная точность в полночь)."""
    if now_msk.month == 1 and now_msk.day == 1:
        return 60.0
    next_ny = datetime(now_msk.year + 1, 1, 1, 0, 0, 0, tzinfo=MSK_TZ)
    diff = (next_ny - now_msk).total_seconds()
    if diff <= 0:
        return 0.5
    if diff > 3600:
        return min(1800.0, diff - 60.0)
    if diff > 15:
        return min(10.0, diff - 5.0)
    return diff + 0.25


async def send_new_year_greeting(
    bot: Bot,
    db: Database,
    chat_id: int,
    *,
    target_chat_id: int | None = None,
    mention_all: bool = True,
    year: int | None = None,
) -> tuple[bool, int]:
    """
    Отправить новогоднюю открытку и поздравление беседы (либо предпросмотр в target_chat_id).
    Возвращает (успех, число_упомянутых_участников).
    """
    dest_id = target_chat_id if target_chat_id is not None else chat_id
    now_msk = datetime.now(MSK_TZ)
    display_year = year or (now_msk.year if (now_msk.month == 1 and now_msk.day == 1) else now_msk.year + 1)

    chat = await db.ensure_chat(chat_id)
    raw_text = (chat.get("new_year_text") or "").strip() or DEFAULT_NEW_YEAR_TEXT
    html_text = format_new_year_text_html(raw_text)
    photo = resolve_new_year_photo(chat)
    custom_photo_used = isinstance(photo, str)

    main_msg = None
    # Telegram ограничивает caption у фото 1024 символами — длинный текст (как стандартный 1400+ симв.)
    # отправляем сразу следом за открыткой, а короткий (<= 950) — прямо в подписи к открытке!
    if photo is not None:
        short_caption_mode = len(raw_text) <= 950 and len(html_text) <= 1020
        caption_to_send = (
            html_text
            if short_caption_mode
            else f"🎄🎆 <b>С Новым {display_year} годом!</b> 🎆🎄"
        )
        photo_sent = False
        try:
            photo_msg = await bot.send_photo(
                chat_id=dest_id,
                photo=photo,
                caption=caption_to_send,
            )
            photo_sent = True
            if short_caption_mode:
                main_msg = photo_msg
        except TelegramAPIError as exc:
            logger.warning(
                "Не удалось отправить новогоднюю открытку в %s (%s), пробую резервный вариант...",
                dest_id,
                exc,
            )
            # Если пользовательский file_id протух — пробуем стандартную открытку
            if custom_photo_used and DEFAULT_NEW_YEAR_PHOTO_PATH.exists():
                try:
                    photo_msg = await bot.send_photo(
                        chat_id=dest_id,
                        photo=FSInputFile(str(DEFAULT_NEW_YEAR_PHOTO_PATH)),
                        caption=caption_to_send,
                    )
                    photo_sent = True
                    if short_caption_mode:
                        main_msg = photo_msg
                except TelegramAPIError:
                    photo_sent = False

        if not photo_sent or not short_caption_mode:
            try:
                main_msg = await bot.send_message(chat_id=dest_id, text=html_text[:4090])
            except TelegramAPIError as exc:
                logger.warning("Не удалось отправить текст новогоднего поздравления в %s: %s", dest_id, exc)
                return False, 0
    else:
        try:
            main_msg = await bot.send_message(chat_id=dest_id, text=html_text[:4090])
        except TelegramAPIError as exc:
            logger.warning("Не удалось отправить текстовое новогоднее поздравление в %s: %s", dest_id, exc)
            return False, 0

    if not mention_all or main_msg is None:
        return True, 0

    # Упоминаем ВСЕХ участников беседы пачками по 5 (лимит push-уведомлений Telegram на 1 сообщение)
    members = await db.list_all_chat_members(chat_id)
    bot_uid = getattr(bot, "id", None)
    targets = [m for m in members if int(m["user_id"]) != bot_uid]
    if not targets:
        return True, 0

    mentioned = 0
    total_batches = (len(targets) + _NEW_YEAR_MENTION_BATCH_SIZE - 1) // _NEW_YEAR_MENTION_BATCH_SIZE
    for batch_idx, offset in enumerate(range(0, len(targets), _NEW_YEAR_MENTION_BATCH_SIZE), start=1):
        batch = targets[offset : offset + _NEW_YEAR_MENTION_BATCH_SIZE]
        hidden_mentions = "".join(
            f'<a href="tg://user?id={int(m["user_id"])}">\u2060</a>' for m in batch
        )
        ping_text = (
            f"🥂 С Новым {display_year} годом! ✨ ({batch_idx}/{total_batches}){hidden_mentions}"
            if total_batches > 1
            else f"🥂 С Новым {display_year} годом, друзья! ✨{hidden_mentions}"
        )
        for attempt in range(2):
            try:
                await bot.send_message(
                    chat_id=dest_id,
                    text=ping_text,
                    reply_to_message_id=main_msg.message_id,
                )
                mentioned += len(batch)
                break
            except TelegramRetryAfter as exc:
                if attempt == 0:
                    await asyncio.sleep(float(exc.retry_after) + 0.5)
                    continue
                break
            except TelegramAPIError:
                break
        if offset + _NEW_YEAR_MENTION_BATCH_SIZE < len(targets):
            await asyncio.sleep(0.45)

    return True, mentioned


async def process_due_new_year_once(
    bot: Bot, db: Database, now_msk: datetime | None = None
) -> int:
    """Отправить новогодние поздравления во все активные беседы 1 января (МСК)."""
    now = now_msk or datetime.now(MSK_TZ)
    if not (now.month == 1 and now.day == 1):
        return 0

    due_chats = await db.list_due_new_year_chats(now.year)
    if not due_chats:
        return 0

    # Фиксируем год ДО отправки, чтобы гарантированно исключить дубли при перезапуске
    for ch in due_chats:
        await db.update_chat_fields(int(ch["chat_id"]), new_year_last_sent_year=now.year)

    async def _deliver(cid: int) -> bool:
        ok, cnt = await send_new_year_greeting(bot, db, cid, mention_all=True, year=now.year)
        if ok:
            logger.info(
                "Новогоднее поздравление %d отправлено в беседу %s (упомянуто участников: %d).",
                now.year,
                cid,
                cnt,
            )
        return ok

    results = await asyncio.gather(
        *(_deliver(int(ch["chat_id"])) for ch in due_chats),
        return_exceptions=True,
    )
    return sum(1 for r in results if r is True)


async def new_year_greeting_worker(bot: Bot, db: Database) -> None:
    """Точный фоновый планировщик новогоднего поздравления ровно в 00:00 МСК 1 января."""
    now0 = datetime.now(MSK_TZ)
    next_yr = now0.year if (now0.month == 1 and now0.day == 1) else now0.year + 1
    logger.info(
        "Фоновый планировщик Нового года запущен (цель: 01.01.%d 00:00:00 МСК).",
        next_yr,
    )
    while True:
        try:
            now = datetime.now(MSK_TZ)
            if now.month == 1 and now.day == 1:
                await process_due_new_year_once(bot, db, now_msk=now)
        except asyncio.CancelledError:
            logger.info("Фоновый планировщик Нового года остановлен.")
            raise
        except Exception as exc:
            logger.exception("Ошибка в планировщике Нового года: %s", exc)

        sleep_sec = calc_new_year_sleep_seconds(datetime.now(MSK_TZ))
        await asyncio.sleep(sleep_sec)

