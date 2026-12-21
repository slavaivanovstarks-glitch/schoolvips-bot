"""Анонимные признания (!признание в ЛС боту) с фильтрами анти-рекламы/стоп-слов и баном от владельца."""

from __future__ import annotations

import secrets
import time
from types import SimpleNamespace

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from handlers.automod import detect_ad_violation, detect_stopword_match
from services.admin_log import send_moderation_log
from utils.command_filter import PrefixCommand
from utils.constants import CONFESSION_COOLDOWN_SECONDS
from utils.formatting import esc, format_duration_ru

router = Router(name="confessions")


class ConfessionStates(StatesGroup):
    waiting_text = State()

# Временное хранилище текста признания при выборе беседы: token -> (user_id, text, created_mono)
_PENDING_CONFESSIONS: dict[str, tuple[int, str, float]] = {}
_PENDING_TTL = 300.0


def _cleanup_pending() -> None:
    now = time.monotonic()
    stale = [k for k, (_, _, ts) in _PENDING_CONFESSIONS.items() if now - ts > _PENDING_TTL]
    for k in stale:
        _PENDING_CONFESSIONS.pop(k, None)


async def _publish_confession(
    bot: Bot,
    db: Database,
    sender_id: int,
    sender_name: str,
    chat_id: int,
    text: str,
) -> tuple[bool, str]:
    """
    Проверить права, КД и фильтры автомодерации, затем опубликовать анонимное признание в беседу.
    Возвращает (ok, сообщение_пользователю_в_ЛС).
    """
    chat = await db.ensure_chat(chat_id)
    member = await db.ensure_member(chat_id, sender_id)
    chat_title = esc(chat.get("title") or f"Чат {chat_id}")

    # 1. Индивидуальный запрет от владельца через админ-панель
    if int(member.get("confession_banned") or 0) == 1:
        return (
            False,
            f"🚫 Владелец беседы <b>{chat_title}</b> отключил вам возможность отправлять анонимные признания.",
        )

    # 2. Защита от флуда (КД)
    now = int(time.time())
    last_ts = int(member.get("last_confession_at") or 0)
    if last_ts > 0 and (now - last_ts) < CONFESSION_COOLDOWN_SECONDS:
        rem = CONFESSION_COOLDOWN_SECONDS - (now - last_ts)
        return (
            False,
            f"⏳ Вы недавно отправляли признание в <b>{chat_title}</b>. "
            f"Подождите ещё <b>{format_duration_ru(rem)}</b>.",
        )

    # 3. Прогон через Анти-рекламу и Стоп-слова выбранной беседы
    if int(chat.get("anti_ad_enabled") or 0) == 1:
        fake_msg = SimpleNamespace(
            text=text,
            caption=None,
            entities=[],
            caption_entities=[],
            forward_from_chat=None,
            forward_origin=None,
        )
        ad_hit = detect_ad_violation(fake_msg, str(chat.get("anti_ad_whitelist") or ""))  # type: ignore[arg-type]
        if ad_hit:
            await send_moderation_log(
                bot,
                db,
                chat_id,
                admin_id=0,
                admin_name="Автомодерация",
                target_id=sender_id,
                target_name=sender_name,
                action_label="🚫 Отклонено признание (Анти-реклама)",
                reason=f"{ad_hit} | Текст: {text[:150]}",
            )
            return False, "❌ Признание отклонено фильтром анти-рекламы беседы (ссылки запрещены)."

    if int(chat.get("stopwords_enabled") or 0) == 1:
        stopwords = await db.list_stopwords(chat_id)
        sw_match = detect_stopword_match(text, stopwords)
        if sw_match:
            matched_word, rule_word = sw_match
            detail = (
                f"«{matched_word}» (фильтр: {rule_word})"
                if matched_word.lower() != rule_word.lower()
                else f"«{matched_word}»"
            )
            await send_moderation_log(
                bot,
                db,
                chat_id,
                admin_id=0,
                admin_name="Автомодерация",
                target_id=sender_id,
                target_name=sender_name,
                action_label="🤬 Отклонено признание (Стоп-слово)",
                reason=f"Запрещённое стоп-слово: {detail}",
            )
            return False, "❌ Признание отклонено фильтром стоп-слов беседы."

    # 4. Публикация анонимного признания в беседу
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=(
                "💌 <b>Анонимное признание</b>\n\n"
                f"<blockquote>{esc(text)}</blockquote>\n\n"
                "<i>Отправить своё признание можно в ЛС боту командой <code>!признание текст</code></i>"
            ),
            disable_web_page_preview=True,
        )
    except TelegramAPIError:
        return False, f"❌ Не удалось отправить сообщение в беседу <b>{chat_title}</b> (проверьте права бота)."

    await db.set_member_fields(chat_id, sender_id, last_confession_at=now)

    # 5. Закрытая запись реального автора в лог администрации (защита от травли/троллинга)
    await send_moderation_log(
        bot,
        db,
        chat_id,
        admin_id=sender_id,
        admin_name=sender_name,
        target_id=sender_id,
        target_name=sender_name,
        action_label="💌 Анонимное признание (автор скрыт в чате)",
        reason=text[:240],
    )

    return True, f"✅ Ваше анонимное признание успешно опубликовано в беседе <b>{chat_title}</b>!"


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("признание", "анонимка", "признания", "confess", prefixes=("!", "/")),
)
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    Command("confess"),
)
async def cmd_confess_in_group(message: Message, bot: Bot) -> None:
    """Напоминание в беседе: анонимные признания отправляются через ЛС боту."""
    kb = None
    try:
        me = await bot.get_me()
        if me.username:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(
                        text="💌 Написать признание боту в ЛС",
                        url=f"https://t.me/{me.username}?start=confess",
                    )
                ]]
            )
    except TelegramAPIError:
        pass

    await message.reply(
        "💌 <b>Анонимные признания SchoolVips</b>\n\n"
        "Чтобы ваше признание осталось анонимным, напишите боту в <b>личные сообщения</b>:\n"
        "<code>/confess Ваш текст признания</code> или <code>!признание Ваш текст</code>\n\n"
        "<i>Бот опубликует сообщение в беседу без указания вашего имени. "
        "Оскорбления, реклама и троллинг запрещены — владелец может отключить доступ нарушителю.</i>",
        reply_markup=kb,
    )


async def _handle_confession_text(
    message: Message, raw_text: str, bot: Bot, db: Database, state: FSMContext
) -> None:
    if not message.from_user:
        return
    uid = message.from_user.id
    uname = message.from_user.full_name
    await db.upsert_user(
        uid,
        message.from_user.username,
        message.from_user.first_name,
        message.from_user.last_name,
        uname,
    )

    text = raw_text.strip()
    if not text:
        await state.set_state(ConfessionStates.waiting_text)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(text="✖️ Отмена", callback_data="cnf:cancel_fsm")
            ]]
        )
        await message.reply(
            "💌 <b>Отправка анонимного признания</b>\n\n"
            "Просто напишите <b>текст вашего признания следующим сообщением</b> (от 5 до 600 символов)!\n\n"
            "<i>Также можно отправлять сразу одной строкой: <code>/confess Ваш текст</code> или <code>!признание Ваш текст</code>.\n"
            "Перезарядка: 10 минут.</i>",
            reply_markup=kb,
        )
        return

    if len(text) < 5:
        await message.reply("❌ Признание слишком короткое (минимум 5 символов). Попробуйте написать подробнее:")
        return
    if len(text) > 600:
        await message.reply("❌ Признание слишком длинное (максимум 600 символов). Сократите текст и отправьте снова:")
        return

    await state.clear()
    chats = await db.list_user_chats_for_confession(uid)
    if not chats:
        await message.reply(
            "ℹ️ Я пока не вижу вас ни в одной беседе.\n"
            "Напишите хотя бы одно сообщение в беседе SchoolVips, и после этого повторите команду здесь!"
        )
        return

    if len(chats) == 1:
        _, reply_text = await _publish_confession(
            bot, db, uid, uname, int(chats[0]["chat_id"]), text
        )
        await message.reply(reply_text)
        return

    # Если участник состоит в нескольких беседах — даём выбрать нужную кнопкой
    _cleanup_pending()
    token = secrets.token_hex(4)
    _PENDING_CONFESSIONS[token] = (uid, text, time.monotonic())
    rows: list[list[InlineKeyboardButton]] = []
    for c in chats[:10]:
        title = (c.get("title") or f"Чат {c['chat_id']}")[:32]
        rows.append([
            InlineKeyboardButton(
                text=f"💬 {title}",
                callback_data=f"cnf:send:{c['chat_id']}:{token}",
            )
        ])
    rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data=f"cnf:cancel:{token}")])

    await message.reply(
        "💌 <b>Выберите беседу для публикации анонимного признания:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(
    F.chat.type == ChatType.PRIVATE,
    Command("confess"),
)
async def cmd_confess_slash_dm(
    message: Message, command: CommandObject, bot: Bot, db: Database, state: FSMContext
) -> None:
    """/confess [текст] (в ЛС боту) — отправить анонимное признание."""
    await _handle_confession_text(message, command.args or "", bot, db, state)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    PrefixCommand("признание", "анонимка", "confess", prefixes=("!", "/")),
)
async def cmd_confess_in_dm(
    message: Message, cmd_args: str, bot: Bot, db: Database, state: FSMContext
) -> None:
    """!признание [текст] / !анонимка [текст] (в ЛС боту) — отправить анонимное признание."""
    await _handle_confession_text(message, cmd_args, bot, db, state)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    ConfessionStates.waiting_text,
    F.text,
    ~F.text.startswith("/"),
)
async def fsm_confess_text_input(
    message: Message, bot: Bot, db: Database, state: FSMContext
) -> None:
    """Принять текст анонимного признания после вызова /confess без аргументов."""
    raw = (message.text or "").strip()
    if raw.lower() in ("отмена", "!отмена", "cancel"):
        await state.clear()
        await message.reply("✖️ Отправка анонимного признания отменена.")
        return
    await _handle_confession_text(message, raw, bot, db, state)


@router.callback_query(F.data.startswith("cnf:"))
async def cb_confess_choose_chat(
    callback: CallbackQuery, bot: Bot, db: Database, state: FSMContext
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    action = parts[1] if len(parts) >= 2 else ""

    if action == "cancel_fsm":
        await state.clear()
        try:
            await callback.message.edit_text("✖️ Отправка анонимного признания отменена.")
        except TelegramAPIError:
            pass
        await callback.answer()
        return

    if action == "cancel" and len(parts) == 3:
        _PENDING_CONFESSIONS.pop(parts[2], None)
        try:
            await callback.message.edit_text("✖️ Отправка признания отменена.")
        except TelegramAPIError:
            pass
        await callback.answer()
        return

    if action != "send" or len(parts) != 4:
        return

    chat_id = int(parts[2])
    token = parts[3]
    pending = _PENDING_CONFESSIONS.pop(token, None)
    if not pending:
        await callback.answer("Срок выбора беседы истёк — отправьте команду !признание заново.", show_alert=True)
        return

    uid, text, _ = pending
    if callback.from_user.id != uid:
        await callback.answer("Это не ваше сообщение.", show_alert=True)
        return

    _, reply_text = await _publish_confession(
        bot, db, uid, callback.from_user.full_name, chat_id, text
    )
    try:
        await callback.message.edit_text(reply_text)
    except TelegramAPIError:
        await callback.message.answer(reply_text)
    await callback.answer()
