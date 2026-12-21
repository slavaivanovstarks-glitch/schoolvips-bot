"""Анти-бот капча / защита от ботов при входе нового участника (включена по умолчанию)."""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    User,
)

from database.db import Database
from services.admin_log import send_moderation_log
from services.scheduler import restore_user_chat_permissions
from utils.formatting import user_mention

logger = logging.getLogger(__name__)
router = Router(name="captcha")

CAPTCHA_TIMEOUT_SECONDS = 60

_CAPTCHA_ITEMS: tuple[tuple[str, str], ...] = (
    ("🔫", "Пистолет"),
    ("🍎", "Яблоко"),
    ("🚗", "Машина"),
    ("🎸", "Гитара"),
    ("⚽", "Мяч"),
    ("🎮", "Геймпад"),
    ("🍕", "Пицца"),
    ("👑", "Корона"),
    ("🔥", "Огонь"),
    ("🚀", "Ракета"),
)

_RESTRICTED_PERMS = ChatPermissions(
    can_send_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
)


@dataclass
class CaptchaChallenge:
    chat_id: int
    chat_title: str
    user: User
    target_emoji: str
    target_label: str
    message_id: int
    attempts_left: int = 2
    task: asyncio.Task | None = None


_ACTIVE_CAPTCHAS: dict[tuple[int, int], CaptchaChallenge] = {}


def cancel_captcha(chat_id: int, user_id: int) -> None:
    ch = _ACTIVE_CAPTCHAS.pop((chat_id, user_id), None)
    if ch and ch.task and not ch.task.done():
        ch.task.cancel()


async def _kick_for_failed_captcha(
    bot: Bot, db: Database, chat_id: int, user: User, reason: str
) -> None:
    try:
        await bot.ban_chat_member(chat_id=chat_id, user_id=user.id)
        await bot.unban_chat_member(chat_id=chat_id, user_id=user.id, only_if_banned=True)
    except TelegramAPIError as exc:
        logger.debug("Не удалось кикнуть пользователя %s после капчи: %s", user.id, exc)

    await send_moderation_log(
        bot,
        db,
        chat_id,
        admin_id=0,
        admin_name="Анти-бот капча",
        target_id=user.id,
        target_name=user.full_name,
        action_label="🤖 Анти-бот кик",
        reason=reason,
    )


async def _captcha_timeout_worker(
    bot: Bot, db: Database, chat_id: int, user_id: int, timeout_seconds: int
) -> None:
    try:
        await asyncio.sleep(timeout_seconds)
        ch = _ACTIVE_CAPTCHAS.pop((chat_id, user_id), None)
        if not ch:
            return
        try:
            await bot.delete_message(chat_id=chat_id, message_id=ch.message_id)
        except TelegramAPIError:
            pass
        await _kick_for_failed_captcha(
            bot, db, chat_id, ch.user, f"Не пройдена анти-бот капча за {timeout_seconds} сек."
        )
    except asyncio.CancelledError:
        return


async def start_member_captcha(
    bot: Bot,
    db: Database,
    chat_id: int,
    chat_title: str,
    user: User,
    timeout_seconds: int = CAPTCHA_TIMEOUT_SECONDS,
) -> bool:
    """
    Ограничить нового участника и выдать ему интерактивную анти-бот капчу.
    Возвращает True, если капча успешно запущена; False — если ограничить не удалось (например, нет прав админа).
    """
    key = (chat_id, user.id)
    if key in _ACTIVE_CAPTCHAS:
        return True

    try:
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user.id,
            permissions=_RESTRICTED_PERMS,
            use_independent_chat_permissions=True,
        )
    except TelegramAPIError as exc:
        logger.debug("Анти-бот капча пропущена (не удалось ограничить %s): %s", user.id, exc)
        return False

    choices = random.sample(_CAPTCHA_ITEMS, 4)
    target_emoji, target_label = choices[0]
    tagged = [(choices[0][0], choices[0][1], "ok")] + [
        (choices[i][0], choices[i][1], f"no{i}") for i in range(1, 4)
    ]
    random.shuffle(tagged)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"{em} {lbl}",
                    callback_data=f"cap:{chat_id}:{user.id}:{tok}",
                )
                for em, lbl, tok in tagged[:2]
            ],
            [
                InlineKeyboardButton(
                    text=f"{em} {lbl}",
                    callback_data=f"cap:{chat_id}:{user.id}:{tok}",
                )
                for em, lbl, tok in tagged[2:]
            ],
        ]
    )

    try:
        sent = await bot.send_message(
            chat_id=chat_id,
            text=(
                f"🤖 <b>Проверка на бота — SchoolVips</b>\n\n"
                f"Привет, {user_mention(user.id, user.full_name)}!\n"
                f"Чтобы подтвердить, что вы не бот и открыть доступ к чату, нажмите кнопку:\n"
                f"👉 <b>{target_emoji} {target_label}</b>\n\n"
                f"⏳ <i>На проверку даётся {timeout_seconds} сек. (2 попытки).</i>"
            ),
            reply_markup=kb,
        )
    except TelegramAPIError:
        await restore_user_chat_permissions(bot, chat_id, user.id)
        return False

    ch = CaptchaChallenge(
        chat_id=chat_id,
        chat_title=chat_title,
        user=user,
        target_emoji=target_emoji,
        target_label=target_label,
        message_id=sent.message_id,
        attempts_left=2,
    )
    ch.task = asyncio.create_task(
        _captcha_timeout_worker(bot, db, chat_id, user.id, timeout_seconds)
    )
    _ACTIVE_CAPTCHAS[key] = ch
    return True


@router.callback_query(F.data.startswith("cap:"))
async def cb_captcha_answer(callback: CallbackQuery, bot: Bot, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        return

    chat_id = int(parts[1])
    target_uid = int(parts[2])
    token = parts[3]

    if callback.from_user.id != target_uid:
        await callback.answer("Эта проверка предназначена для другого участника!", show_alert=True)
        return

    key = (chat_id, target_uid)
    ch = _ACTIVE_CAPTCHAS.get(key)
    if not ch:
        await callback.answer("Проверка уже завершена.", show_alert=True)
        return

    if token == "ok":
        _ACTIVE_CAPTCHAS.pop(key, None)
        if ch.task and not ch.task.done():
            ch.task.cancel()
        await restore_user_chat_permissions(bot, chat_id, target_uid)
        try:
            await callback.message.delete()
        except TelegramAPIError:
            pass
        await callback.answer("✅ Проверка пройдена! Добро пожаловать в SchoolVips!")

        from handlers.welcome import send_welcome_now

        await send_welcome_now(bot, db, chat_id, ch.chat_title, ch.user)
        return

    # Ошибочный ответ
    ch.attempts_left -= 1
    if ch.attempts_left > 0:
        await callback.answer(
            f"❌ Неверно! Осталась ещё {ch.attempts_left} попытка — нажмите «{ch.target_emoji} {ch.target_label}».",
            show_alert=True,
        )
        return

    _ACTIVE_CAPTCHAS.pop(key, None)
    if ch.task and not ch.task.done():
        ch.task.cancel()
    try:
        await callback.message.delete()
    except TelegramAPIError:
        pass
    await _kick_for_failed_captcha(
        bot, db, chat_id, ch.user, "2 неверных ответа в анти-бот капче."
    )
    await callback.answer("❌ Проверка не пройдена. Вы исключены из беседы.", show_alert=True)
