"""Игра «Крокодил / Объясни слово» (!крокодил, !стоп крокодил) с генератором случайных слов."""

from __future__ import annotations

import asyncio
import random
import re
import secrets
import time
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from services.permissions import has_permission, is_chat_owner
from utils.command_filter import PrefixCommand
from utils.constants import CROCODILE_WORDS, DEFAULT_CROCODILE_COOLDOWN
from utils.formatting import esc, format_coins, format_duration_ru, user_mention

router = Router(name="crocodile")

CROC_ROUND_SECONDS = 180   # 3 минуты на раунд
CROC_MAX_REROLLS = 3
CROC_GUESSER_COINS = 60
CROC_GUESSER_XP = 2
CROC_HOST_COINS = 30
CROC_HOST_XP = 1

_WORD_SPLIT_RE = re.compile(r"[а-яёa-z0-9]+", re.IGNORECASE)


def _normalize_word(text: str) -> str:
    return text.strip().lower().replace("ё", "е")


def check_crocodile_match(message_text: str, target_word: str) -> bool:
    """Проверить, содержится ли угаданное слово в сообщении игрока (без учёта ё/е и регистра)."""
    norm_target = _normalize_word(target_word)
    norm_msg = _normalize_word(message_text)
    if norm_msg == norm_target:
        return True
    # Для составных слов (например, "подводная лодка") проверяем целую фразу
    if " " in norm_target:
        return norm_target in norm_msg
    tokens = _WORD_SPLIT_RE.findall(norm_msg)
    return norm_target in tokens


@dataclass
class CrocodileRound:
    round_id: str
    chat_id: int
    host_id: int
    host_name: str
    word: str
    message_id: int = 0
    rerolls_left: int = CROC_MAX_REROLLS
    hint_shown: bool = False
    finished: bool = False
    used_words: set[str] = field(default_factory=set)
    timer_task: asyncio.Task | None = None


_ACTIVE_CROC: dict[int, CrocodileRound] = {}    # chat_id -> CrocodileRound
_CROC_BY_ID: dict[str, CrocodileRound] = {}     # round_id -> CrocodileRound
_RECENT_WORDS: dict[int, list[str]] = {}        # chat_id -> последние 30 слов (без повторов)


def pick_random_crocodile_word(chat_id: int, exclude: set[str] | None = None) -> str:
    """Выбрать случайное слово без недавних повторов в этой беседе."""
    recent = _RECENT_WORDS.setdefault(chat_id, [])
    blocked = set(recent) | (exclude or set())
    candidates = [w for w in CROCODILE_WORDS if w not in blocked]
    if not candidates:
        recent.clear()
        candidates = [w for w in CROCODILE_WORDS if w not in (exclude or set())] or list(CROCODILE_WORDS)
    chosen = random.choice(candidates)
    recent.append(chosen)
    if len(recent) > 35:
        recent.pop(0)
    return chosen


def _mask_hint(word: str) -> str:
    letters = len(word.replace(" ", ""))
    first = word[0].upper()
    masked = first + "".join(" " if ch == " " else " _" for ch in word[1:])
    return f"<code>{masked}</code> ({letters} букв)"


def _render_croc_text(rd: CrocodileRound) -> str:
    hint_line = f"\n💡 Подсказка: {_mask_hint(rd.word)}" if rd.hint_shown else ""
    return (
        f"🐊 <b>Крокодил — Объясни слово!</b>\n\n"
        f"🎤 Ведущий: {user_mention(rd.host_id, rd.host_name)}\n"
        f"📝 Ведущий должен объяснить загаданное слово в чате, <b>не называя само слово и однокоренные</b>!{hint_line}\n\n"
        f"💬 <i>Пишите свои догадки прямо в чат! На раунд даётся 3 минуты.</i>\n"
        f"🏆 Награда: угадавшему <b>+{CROC_GUESSER_COINS} SV / +{CROC_GUESSER_XP} XP</b>, "
        f"ведущему <b>+{CROC_HOST_COINS} SV / +{CROC_HOST_XP} XP</b>."
    )


def _build_croc_keyboard(rd: CrocodileRound) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="👁 Посмотреть слово (ведущий)", callback_data=f"crc:see:{rd.round_id}")],
        [
            InlineKeyboardButton(
                text=f"🔄 Другое слово ({rd.rerolls_left})",
                callback_data=f"crc:new:{rd.round_id}",
            ),
            InlineKeyboardButton(
                text="💡 Подсказка",
                callback_data=f"crc:hint:{rd.round_id}",
            ),
        ],
        [InlineKeyboardButton(text="❌ Завершить раунд", callback_data=f"crc:stop:{rd.round_id}")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _cleanup_croc(rd: CrocodileRound) -> None:
    rd.finished = True
    if rd.timer_task and not rd.timer_task.done():
        rd.timer_task.cancel()
    if _ACTIVE_CROC.get(rd.chat_id) is rd:
        _ACTIVE_CROC.pop(rd.chat_id, None)
    _CROC_BY_ID.pop(rd.round_id, None)


async def _get_croc_cooldown_remaining(db: Database, chat_id: int) -> int:
    """Вернуть оставшееся время КД для «Крокодила» в секундах (0 — можно запускать)."""
    chat = await db.ensure_chat(chat_id)
    cd_sec = max(0, int(chat.get("crocodile_cooldown", DEFAULT_CROCODILE_COOLDOWN)))
    if cd_sec <= 0:
        return 0
    last_ts = int(chat.get("last_crocodile_at", 0))
    if last_ts <= 0:
        return 0
    rem = cd_sec - (int(time.time()) - last_ts)
    return max(0, rem)


async def _mark_croc_cooldown(db: Database, chat_id: int) -> None:
    """Зафиксировать время завершения раунда «Крокодил» для отсчёта КД."""
    await db.update_chat_fields(chat_id, last_crocodile_at=int(time.time()))


async def _croc_timeout_worker(bot: Bot, db: Database, rd: CrocodileRound) -> None:
    try:
        await asyncio.sleep(CROC_ROUND_SECONDS)
        if rd.finished or _ACTIVE_CROC.get(rd.chat_id) is not rd:
            return
        _cleanup_croc(rd)
        await _mark_croc_cooldown(db, rd.chat_id)
        try:
            await bot.edit_message_reply_markup(
                chat_id=rd.chat_id, message_id=rd.message_id, reply_markup=None
            )
        except TelegramAPIError:
            pass
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🐊 Начать новый раунд!", callback_data=f"crc:host:{rd.chat_id}")]
            ]
        )
        await bot.send_message(
            chat_id=rd.chat_id,
            text=(
                f"⌛ <b>Время раунда «Крокодил» вышло!</b>\n"
                f"Загаданное слово было: <b>{esc(rd.word.upper())}</b>."
            ),
            reply_markup=kb,
        )
    except asyncio.CancelledError:
        pass


async def _start_new_round(
    bot: Bot,
    db: Database,
    chat_id: int,
    host_id: int,
    host_name: str,
    reply_to_message_id: int | None = None,
) -> CrocodileRound:
    rid = secrets.token_hex(4)
    word = pick_random_crocodile_word(chat_id)
    rd = CrocodileRound(
        round_id=rid,
        chat_id=chat_id,
        host_id=host_id,
        host_name=host_name,
        word=word,
        used_words={word},
    )
    sent = await bot.send_message(
        chat_id=chat_id,
        text=_render_croc_text(rd),
        reply_markup=_build_croc_keyboard(rd),
        reply_to_message_id=reply_to_message_id,
    )
    rd.message_id = sent.message_id
    _ACTIVE_CROC[chat_id] = rd
    _CROC_BY_ID[rid] = rd
    rd.timer_task = asyncio.create_task(_croc_timeout_worker(bot, db, rd), name=f"croc_{rid}")
    return rd


# ==============================================================================
# Команды !крокодил и !стоп крокодил
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп крокодил", "остановить крокодил"),
)
async def cmd_stop_crocodile(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    if not message.from_user:
        return
    rd = _ACTIVE_CROC.get(message.chat.id)
    if not rd:
        await message.reply("ℹ️ Сейчас в беседе нет активного раунда «Крокодил».")
        return
    allowed = (
        message.from_user.id == rd.host_id
        or await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id)
        or await has_permission(bot, db, config, message.chat.id, message.from_user.id, "can_mute")
    )
    if not allowed:
        await message.reply("❌ Остановить раунд может ведущий, модератор или владелец.")
        return

    word = rd.word
    _cleanup_croc(rd)
    await _mark_croc_cooldown(db, rd.chat_id)
    try:
        await bot.edit_message_reply_markup(
            chat_id=rd.chat_id, message_id=rd.message_id, reply_markup=None
        )
    except TelegramAPIError:
        pass
    await message.reply(f"🛑 Раунд «Крокодил» завершён! Загаданное слово: <b>{esc(word.upper())}</b>.")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("крокодил", "объясни слово", "crocodile"),
)
async def cmd_start_crocodile(message: Message, bot: Bot, db: Database) -> None:
    """Запустить раунд игры «Крокодил» (!крокодил)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if message.chat.id in _ACTIVE_CROC:
        rd = _ACTIVE_CROC[message.chat.id]
        await message.reply(
            f"🐊 Раунд «Крокодил» уже идёт! Ведущий: {user_mention(rd.host_id, rd.host_name)}.\n"
            f"Пишите догадки прямо в чат! (Остановить: <code>!стоп крокодил</code>)"
        )
        return

    rem = await _get_croc_cooldown_remaining(db, message.chat.id)
    if rem > 0:
        await message.reply(
            f"⏳ Перезарядка игры «Крокодил»! Следующий раунд можно запустить через "
            f"<b>{format_duration_ru(rem)}</b>."
        )
        return

    await _start_new_round(
        bot,
        db,
        message.chat.id,
        message.from_user.id,
        message.from_user.full_name,
        reply_to_message_id=message.message_id,
    )


@router.callback_query(F.data.startswith("crc:"))
async def cb_crocodile(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, param = parts[1], parts[2]
    uid = callback.from_user.id

    # Кнопка «Стать новым ведущим» после завершения предыдущего раунда
    if action == "host":
        chat_id = int(param)
        if chat_id in _ACTIVE_CROC:
            await callback.answer("🐊 Новый раунд уже запущен!", show_alert=True)
            return
        chat = await db.ensure_chat(chat_id)
        if not chat["fun_enabled"]:
            await callback.answer("ℹ️ Раздел веселья временно отключён владельцем.", show_alert=True)
            return
        rem = await _get_croc_cooldown_remaining(db, chat_id)
        if rem > 0:
            await callback.answer(
                f"⏳ Перезарядка «Крокодила»! Подождите {format_duration_ru(rem, compact=True)}.",
                show_alert=True,
            )
            return
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await _start_new_round(bot, db, chat_id, uid, callback.from_user.full_name)
        await callback.answer("🎤 Вы стали ведущим! Нажмите «👁 Посмотреть слово».")
        return

    rd = _CROC_BY_ID.get(param)
    if not rd or rd.finished:
        await callback.answer("🐊 Этот раунд уже завершён.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    if action == "see":
        if uid != rd.host_id:
            await callback.answer("🤫 Слово видит только ведущий раунда!", show_alert=True)
            return
        await callback.answer(
            f"🐊 Ваше загаданное слово:\n\n👉 {rd.word.upper()} 👈\n\nОбъясните его в чате без однокоренных слов!",
            show_alert=True,
        )
        return

    if action == "new":
        if uid != rd.host_id:
            await callback.answer("❌ Менять слово может только ведущий!", show_alert=True)
            return
        if rd.rerolls_left <= 0:
            await callback.answer("❌ Лимит замен слова в этом раунде исчерпан!", show_alert=True)
            return
        rd.rerolls_left -= 1
        rd.hint_shown = False
        new_word = pick_random_crocodile_word(rd.chat_id, exclude=rd.used_words)
        rd.word = new_word
        rd.used_words.add(new_word)
        try:
            await callback.message.edit_text(_render_croc_text(rd), reply_markup=_build_croc_keyboard(rd))
        except TelegramBadRequest:
            pass
        await callback.answer(
            f"🔄 Новое слово:\n\n👉 {rd.word.upper()} 👈",
            show_alert=True,
        )
        return

    if action == "hint":
        if uid != rd.host_id:
            await callback.answer("❌ Дать подсказку может только ведущий!", show_alert=True)
            return
        if rd.hint_shown:
            await callback.answer("💡 Подсказка уже показана в сообщении!", show_alert=True)
            return
        rd.hint_shown = True
        try:
            await callback.message.edit_text(_render_croc_text(rd), reply_markup=_build_croc_keyboard(rd))
        except TelegramBadRequest:
            pass
        await callback.answer("💡 Подсказка открыта для всех!")
        return

    if action == "stop":
        allowed = (
            uid == rd.host_id
            or await is_chat_owner(bot, db, config, rd.chat_id, uid)
            or await has_permission(bot, db, config, rd.chat_id, uid, "can_mute")
        )
        if not allowed:
            await callback.answer("❌ Завершить раунд может ведущий или модератор.", show_alert=True)
            return
        word = rd.word
        _cleanup_croc(rd)
        await _mark_croc_cooldown(db, rd.chat_id)
        try:
            await callback.message.edit_text(
                f"🛑 Раунд «Крокодил» завершён.\nЗагаданное слово было: <b>{esc(word.upper())}</b>."
            )
        except TelegramBadRequest:
            pass
        await callback.answer("Раунд завершён.")


# ==============================================================================
# Отслеживание догадок в чате (срабатывает ТОЛЬКО когда в чате идёт Крокодил и текст совпал!)
# ==============================================================================
class IsCrocodileHit(BaseFilter):
    """Фильтр срабатывает ТОЛЬКО если в чате активен Крокодил и сообщение содержит загаданное слово."""

    async def __call__(self, message: Message) -> bool:
        if not message.text or not message.from_user or message.from_user.is_bot:
            return False
        if message.text.strip().startswith(("!", "+", "-", "/")):
            return False
        rd = _ACTIVE_CROC.get(message.chat.id)
        if not rd or rd.finished:
            return False
        return check_crocodile_match(message.text, rd.word)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    IsCrocodileHit(),
)
async def on_crocodile_word_guessed(message: Message, bot: Bot, db: Database) -> None:
    """Обработка угаданного слова (или фола, если ведущий сам случайно написал слово)."""
    if not message.from_user:
        return
    rd = _ACTIVE_CROC.get(message.chat.id)
    if not rd or rd.finished:
        return

    # Если ведущий сам написал загаданное слово — засчитываем фол и выдаём новое слово!
    if message.from_user.id == rd.host_id:
        old_word = rd.word
        new_word = pick_random_crocodile_word(rd.chat_id, exclude=rd.used_words)
        rd.word = new_word
        rd.used_words.add(new_word)
        rd.hint_shown = False
        try:
            await bot.edit_message_text(
                chat_id=rd.chat_id,
                message_id=rd.message_id,
                text=_render_croc_text(rd),
                reply_markup=_build_croc_keyboard(rd),
            )
        except TelegramAPIError:
            pass
        await message.reply(
            f"⚠️ Ведущий случайно раскрыл слово <b>«{esc(old_word)}»</b>!\n"
            f"🔄 Слово автоматически заменено — нажмите <b>«👁 Посмотреть слово»</b> выше."
        )
        return

    # Угадал другой участник — победа!
    word = rd.word
    _cleanup_croc(rd)
    await _mark_croc_cooldown(db, rd.chat_id)
    try:
        await bot.edit_message_reply_markup(
            chat_id=rd.chat_id, message_id=rd.message_id, reply_markup=None
        )
    except TelegramAPIError:
        pass

    await db.add_balance(rd.chat_id, message.from_user.id, CROC_GUESSER_COINS)
    await db.add_xp(rd.chat_id, message.from_user.id, CROC_GUESSER_XP)
    await db.add_balance(rd.chat_id, rd.host_id, CROC_HOST_COINS)
    await db.add_xp(rd.chat_id, rd.host_id, CROC_HOST_XP)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🐊 Стать новым ведущим!", callback_data=f"crc:host:{rd.chat_id}")]
        ]
    )
    await message.reply(
        f"🎉🐊 <b>Слово угадано!</b>\n\n"
        f"🏆 Победитель: {user_mention(message.from_user.id, message.from_user.full_name)}\n"
        f"🔑 Загаданное слово: <b>{esc(word.upper())}</b>\n\n"
        f"💰 {user_mention(message.from_user.id, message.from_user.full_name)}: "
        f"<b>+{format_coins(CROC_GUESSER_COINS)}</b> и <b>+{CROC_GUESSER_XP} XP</b>\n"
        f"🎤 Ведущему {user_mention(rd.host_id, rd.host_name)}: "
        f"<b>+{format_coins(CROC_HOST_COINS)}</b> и <b>+{CROC_HOST_XP} XP</b>!",
        reply_markup=kb,
    )
