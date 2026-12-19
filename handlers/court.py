"""Ролевая игра «Суд SchoolVips» (!суд, !стоп суд) с ролями, уликами и предвыдачей ролей в админ-панели."""

from __future__ import annotations

import asyncio
import random
import secrets
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from config import Config
from database.db import Database
from services.permissions import has_permission, is_chat_owner
from utils.command_filter import PrefixCommand
from utils.constants import (
    COURT_CASES,
    COURT_ROLES,
    COURT_SENTENCES,
    COURT_WITNESS_CLUES,
)
from utils.formatting import esc, user_mention

router = Router(name="court")

COURT_MIN_PLAYERS = 3
COURT_MAX_PLAYERS = 12
COURT_LOBBY_SECONDS = 60
COURT_SPEECH_SECONDS = 45
COURT_WITNESS_SECONDS = 35
COURT_VOTE_SECONDS = 30
COURT_SENTENCE_SECONDS = 25


@dataclass
class CourtPlayer:
    user_id: int
    full_name: str
    role: str = "juror"  # judge, prosecutor, defendant, lawyer, witness, juror


@dataclass
class CourtGame:
    game_id: str
    chat_id: int
    creator_id: int
    phase: str = "lobby"  # lobby, prosecution, defense, witness, vote, sentence, finished
    case_text: str = ""
    witness_clue: str = ""
    players: dict[int, CourtPlayer] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    votes: dict[int, str] = field(default_factory=dict)  # voter_id -> 'guilty' | 'innocent'
    sentence_choices: list[tuple[str, str]] = field(default_factory=list)
    chosen_sentence: tuple[str, str] | None = None
    lobby_msg_id: int = 0
    phase_msg_id: int = 0
    phase_event: asyncio.Event = field(default_factory=asyncio.Event)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None


_ACTIVE_COURTS: dict[int, CourtGame] = {}
_COURT_BY_ID: dict[str, CourtGame] = {}


def assign_court_roles(
    player_ids: list[int], preset_roles: dict[int, str] | None = None
) -> dict[int, str]:
    """
    Распределить роли для «Суда SchoolVips» с учётом предвыдачи владельца из админ-панели.
    3 игрока: Судья, Прокурор, Обвиняемый
    4 игрока: + Адвокат
    5 игроков: + Свидетель
    6+ игроков: + Присяжные
    """
    n = len(player_ids)
    pool: list[str] = ["judge", "prosecutor", "defendant"]
    if n >= 4:
        pool.append("lawyer")
    if n >= 5:
        pool.append("witness")
    while len(pool) < n:
        pool.append("juror")
    pool = pool[:n]

    assigned: dict[int, str] = {}
    remaining_pool = list(pool)

    # 1. Применяем предвыдачу ролей от владельца (как в Мафии!)
    if preset_roles:
        for uid in player_ids:
            wanted = preset_roles.get(uid)
            if not wanted or wanted not in COURT_ROLES:
                continue
            if wanted in remaining_pool:
                assigned[uid] = wanted
                remaining_pool.remove(wanted)
            elif remaining_pool:
                # Если роль (например, Свидетель при 3 игроках) не влезла в базовый пул — заменяем свободную
                assigned[uid] = wanted
                if "juror" in remaining_pool:
                    remaining_pool.remove("juror")
                else:
                    remaining_pool.pop()

    # 2. Остальные роли раздаём случайно
    leftover = [uid for uid in player_ids if uid not in assigned]
    random.shuffle(leftover)
    random.shuffle(remaining_pool)
    for uid, role in zip(leftover, remaining_pool):
        assigned[uid] = role
    return assigned


def _cleanup_court(game: CourtGame) -> None:
    game.phase = "finished"
    game.phase_event.set()
    if game.task and not game.task.done():
        game.task.cancel()
    if _ACTIVE_COURTS.get(game.chat_id) is game:
        _ACTIVE_COURTS.pop(game.chat_id, None)
    _COURT_BY_ID.pop(game.game_id, None)


def _find_by_role(game: CourtGame, role: str) -> CourtPlayer | None:
    for uid in game.order:
        p = game.players[uid]
        if p.role == role:
            return p
    return None


def _render_lobby_text(game: CourtGame) -> str:
    plist = "\n".join(
        f"{i}. {user_mention(uid, game.players[uid].full_name)}"
        for i, uid in enumerate(game.order, start=1)
    )
    return (
        f"⚖️ <b>Суд SchoolVips — Набор участников заседания!</b>\n\n"
        f"🎭 <b>Роли:</b> 👨‍⚖️ Судья, 💼 Прокурор, ⛓ Обвиняемый, 📜 Адвокат (от 4), 🕵️ Свидетель (от 5), 👥 Присяжные (от 6+).\n"
        f"🎮 <i>Игра на интерес и отыгрыш — без ставок и призового фонда!</i>\n\n"
        f"👥 Записались (<b>{len(game.order)}/{COURT_MAX_PLAYERS}</b>, мин. {COURT_MIN_PLAYERS}):\n"
        f"{plist}\n\n"
        f"⏳ Заседание начнётся через {COURT_LOBBY_SECONDS} сек. (или инициатор может нажать «Начать»)."
    )


def _build_lobby_keyboard(game: CourtGame, bot_username: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=f"⚖️ Присоединиться ({len(game.order)}/{COURT_MAX_PLAYERS})", callback_data=f"crt:join:{game.game_id}")],
    ]
    if bot_username:
        rows.append([
            InlineKeyboardButton(
                text="📩 Открыть ЛС с ботом (для секретной улики)",
                url=f"https://t.me/{bot_username}?start=court_{game.chat_id}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="▶️ Начать заседание", callback_data=f"crt:start:{game.game_id}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"crt:cancel:{game.game_id}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def join_court_from_deeplink(bot: Bot, db: Database, chat_id: int, user: User) -> str:
    """Мгновенная запись на Суд SchoolVips через /start court_<chat_id> в ЛС бота."""
    game = _ACTIVE_COURTS.get(chat_id)
    if not game or game.phase != "lobby":
        return "ℹ️ Сейчас в этой беседе не идёт набор на «Суд SchoolVips»."
    async with game.lock:
        if user.id in game.players:
            return "✅ Вы уже записаны на заседание Суда SchoolVips! Возвращайтесь в беседу."
        if len(game.order) >= COURT_MAX_PLAYERS:
            return "❌ Все места в зале суда уже заняты!"
        game.players[user.id] = CourtPlayer(user.id, user.full_name)
        game.order.append(user.id)
        try:
            me = await bot.get_me()
            await bot.edit_message_text(
                chat_id=game.chat_id,
                message_id=game.lobby_msg_id,
                text=_render_lobby_text(game),
                reply_markup=_build_lobby_keyboard(game, me.username),
            )
        except TelegramAPIError:
            pass
    return "⚖️ Вы успешно записались на заседание «Суд SchoolVips»! Возвращайтесь в беседу."


def _render_vote_text(game: CourtGame) -> str:
    guilty_cnt = sum(1 for v in game.votes.values() if v == "guilty")
    inno_cnt = sum(1 for v in game.votes.values() if v == "innocent")
    defendant = _find_by_role(game, "defendant")
    def_str = user_mention(defendant.user_id, defendant.full_name) if defendant else "Обвиняемый"
    return (
        f"🗳 <b>Суд удаляется на голосование!</b>\n\n"
        f"⛓ Подсудимый: {def_str}\n"
        f"📂 Дело: <i>{esc(game.case_text)}</i>\n\n"
        f"⚖️ Виновен: <b>{guilty_cnt}</b> • 🕊 Невиновен: <b>{inno_cnt}</b>\n\n"
        f"<i>Голосуют Присяжные, Свидетель и Судья (а при 3 игроках — вся беседа!). При ничьей решает Судья.\n"
        f"⏳ На голосование {COURT_VOTE_SECONDS} сек.</i>"
    )


def _build_vote_keyboard(game: CourtGame) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⚖️ Виновен!", callback_data=f"crt:vote:{game.game_id}:guilty"),
                InlineKeyboardButton(text="🕊 Невиновен!", callback_data=f"crt:vote:{game.game_id}:innocent"),
            ]
        ]
    )


async def _run_court_loop(bot: Bot, db: Database, game: CourtGame) -> None:
    try:
        # 1. Ожидание набора
        game.phase_event.clear()
        try:
            await asyncio.wait_for(game.phase_event.wait(), timeout=COURT_LOBBY_SECONDS)
        except asyncio.TimeoutError:
            pass

        async with game.lock:
            if game.phase == "finished":
                return
            if len(game.order) < COURT_MIN_PLAYERS:
                _cleanup_court(game)
                try:
                    await bot.edit_message_text(
                        chat_id=game.chat_id,
                        message_id=game.lobby_msg_id,
                        text="🚫 <b>Заседание «Суда SchoolVips» отменено:</b> нужно минимум 3 участника.",
                    )
                except TelegramAPIError:
                    pass
                return

            presets = await db.get_court_preset_roles(game.chat_id)
            assigned = assign_court_roles(game.order, presets)
            for uid, rkey in assigned.items():
                game.players[uid].role = rkey
            await db.clear_court_preset_roles_for_users(game.chat_id, game.order)

            game.case_text = random.choice(COURT_CASES)
            game.witness_clue = random.choice(COURT_WITNESS_CLUES)
            game.phase = "prosecution"

        # Убираем кнопки лобби
        try:
            await bot.edit_message_reply_markup(
                chat_id=game.chat_id, message_id=game.lobby_msg_id, reply_markup=None
            )
        except TelegramAPIError:
            pass

        # Рассылка карточек ролей в ЛС (если открыт ЛС — особенно полезно для Свидетеля с секретной уликой!)
        for uid in game.order:
            p = game.players[uid]
            rinfo = COURT_ROLES[p.role]
            extra = (
                f"\n\n🔐 <b>Ваша секретная улика:</b>\n{game.witness_clue}"
                if p.role == "witness"
                else ""
            )
            try:
                await bot.send_message(
                    chat_id=uid,
                    text=(
                        f"⚖️ <b>Суд SchoolVips — Ваша роль:</b>\n"
                        f"{rinfo.emoji} <b>{esc(rinfo.name)}</b>\n\n"
                        f"📋 {esc(rinfo.goal)}\n"
                        f"📂 <b>Дело:</b> {esc(game.case_text)}{extra}"
                    ),
                )
            except TelegramAPIError:
                pass

        # Публичное открытие заседания и состав суда
        role_lines: list[str] = []
        for rkey in ("judge", "prosecutor", "defendant", "lawyer", "witness", "juror"):
            rinfo = COURT_ROLES[rkey]
            holders = [game.players[u] for u in game.order if game.players[u].role == rkey]
            if not holders:
                continue
            names = ", ".join(user_mention(h.user_id, h.full_name) for h in holders)
            role_lines.append(f"• {rinfo.emoji} <b>{esc(rinfo.name)}:</b> {names}")

        await bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"⚖️ <b>ВСТАТЬ, СУД ИДЁТ! Заседание SchoolVips открыто!</b>\n\n"
                f"📂 <b>Слушается дело:</b>\n«<i>{esc(game.case_text)}</i>»\n\n"
                f"🎭 <b>Состав участников процесса:</b>\n" + "\n".join(role_lines)
            ),
        )

        # 2. Фаза Прокурора
        prosecutor = _find_by_role(game, "prosecutor")
        if prosecutor:
            game.phase = "prosecution"
            game.phase_event.clear()
            kb_next = InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="✅ Закончить обвинительную речь", callback_data=f"crt:next:{game.game_id}")]]
            )
            sent = await bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"💼 <b>Слово предоставляется Прокурору — {user_mention(prosecutor.user_id, prosecutor.full_name)}!</b>\n"
                    f"Изложите обвинение в чате (<b>{COURT_SPEECH_SECONDS} сек.</b>)."
                ),
                reply_markup=kb_next,
            )
            game.phase_msg_id = sent.message_id
            try:
                await asyncio.wait_for(game.phase_event.wait(), timeout=COURT_SPEECH_SECONDS)
            except asyncio.TimeoutError:
                pass
            if game.phase == "finished":
                return
            try:
                await bot.edit_message_reply_markup(chat_id=game.chat_id, message_id=sent.message_id, reply_markup=None)
            except TelegramAPIError:
                pass

        # 3. Фаза Защиты (Обвиняемый и Адвокат)
        defendant = _find_by_role(game, "defendant")
        lawyer = _find_by_role(game, "lawyer")
        game.phase = "defense"
        game.phase_event.clear()
        def_mentions = [
            user_mention(p.user_id, p.full_name)
            for p in (defendant, lawyer)
            if p is not None
        ]
        kb_def = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="✅ Закончить речь защиты", callback_data=f"crt:next:{game.game_id}")]]
        )
        sent = await bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"⛓ <b>Слово стороне защиты: {' и '.join(def_mentions)}!</b>\n"
                f"Представьте своё алиби и опровергните обвинение (<b>{COURT_SPEECH_SECONDS} сек.</b>)."
            ),
            reply_markup=kb_def,
        )
        game.phase_msg_id = sent.message_id
        try:
            await asyncio.wait_for(game.phase_event.wait(), timeout=COURT_SPEECH_SECONDS)
        except asyncio.TimeoutError:
            pass
        if game.phase == "finished":
            return
        try:
            await bot.edit_message_reply_markup(chat_id=game.chat_id, message_id=sent.message_id, reply_markup=None)
        except TelegramAPIError:
            pass

        # 4. Фаза Свидетеля (если есть Свидетель)
        witness = _find_by_role(game, "witness")
        if witness:
            game.phase = "witness"
            game.phase_event.clear()
            kb_wit = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🔍 Посмотреть мою улику (Свидетель)", callback_data=f"crt:clue:{game.game_id}")],
                    [InlineKeyboardButton(text="✅ Закончить показания", callback_data=f"crt:next:{game.game_id}")],
                ]
            )
            sent = await bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"🕵️ <b>В зал вызывается Свидетель — {user_mention(witness.user_id, witness.full_name)}!</b>\n"
                    f"Нажмите кнопку ниже, чтобы посмотреть секретную улику, и расскажите суду, что видели (<b>{COURT_WITNESS_SECONDS} сек.</b>)."
                ),
                reply_markup=kb_wit,
            )
            game.phase_msg_id = sent.message_id
            try:
                await asyncio.wait_for(game.phase_event.wait(), timeout=COURT_WITNESS_SECONDS)
            except asyncio.TimeoutError:
                pass
            if game.phase == "finished":
                return
            try:
                await bot.edit_message_reply_markup(chat_id=game.chat_id, message_id=sent.message_id, reply_markup=None)
            except TelegramAPIError:
                pass

        # 5. Фаза Голосования Присяжных и Суда
        game.phase = "vote"
        game.votes.clear()
        game.phase_event.clear()
        sent = await bot.send_message(
            chat_id=game.chat_id,
            text=_render_vote_text(game),
            reply_markup=_build_vote_keyboard(game),
        )
        game.phase_msg_id = sent.message_id
        try:
            await asyncio.wait_for(game.phase_event.wait(), timeout=COURT_VOTE_SECONDS)
        except asyncio.TimeoutError:
            pass
        if game.phase == "finished":
            return
        try:
            await bot.edit_message_reply_markup(chat_id=game.chat_id, message_id=sent.message_id, reply_markup=None)
        except TelegramAPIError:
            pass

        # Подсчёт вердикта (при ничьей решающий голос у Судьи!)
        guilty_cnt = sum(1 for v in game.votes.values() if v == "guilty")
        inno_cnt = sum(1 for v in game.votes.values() if v == "innocent")
        judge = _find_by_role(game, "judge")
        if guilty_cnt > inno_cnt:
            is_guilty = True
        elif inno_cnt > guilty_cnt:
            is_guilty = False
        else:
            judge_vote = game.votes.get(judge.user_id) if judge else None
            is_guilty = judge_vote == "guilty" if judge_vote else random.choice([True, False])

        def_str = user_mention(defendant.user_id, defendant.full_name) if defendant else "Обвиняемый"

        if not is_guilty:
            _cleanup_court(game)
            await bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"🕊 <b>ВЕРДИКТ СУДА SCHOOLVIPS: НЕВИНОВЕН!</b>\n\n"
                    f"📊 Голоса: ⚖️ Виновен — <b>{guilty_cnt}</b> | 🕊 Невиновен — <b>{inno_cnt}</b>\n"
                    f"🎉 {def_str} полностью оправдан(а) и освобождён(а) прямо в зале суда!\n"
                    f"<i>Спасибо всем за отличное заседание!</i>"
                ),
            )
            return

        # 6. Признан ВИНОВНЫМ -> Судья выбирает шуточный приговор!
        game.phase = "sentence"
        game.sentence_choices = random.sample(list(COURT_SENTENCES), k=3)
        game.chosen_sentence = None
        game.phase_event.clear()

        s_rows = [
            [InlineKeyboardButton(text=title, callback_data=f"crt:sent:{game.game_id}:{idx}")]
            for idx, (title, _) in enumerate(game.sentence_choices)
        ]
        judge_str = user_mention(judge.user_id, judge.full_name) if judge else "Судья"
        sent = await bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"⚖️ <b>ВЕРДИКТ: ВИНОВЕН!</b> (⚖️ {guilty_cnt} против 🕊 {inno_cnt})\n\n"
                f"👨‍⚖️ {judge_str}, выберите приговор для {def_str} за <b>{COURT_SENTENCE_SECONDS} сек.</b>:"
            ),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=s_rows),
        )
        game.phase_msg_id = sent.message_id
        try:
            await asyncio.wait_for(game.phase_event.wait(), timeout=COURT_SENTENCE_SECONDS)
        except asyncio.TimeoutError:
            pass
        if game.phase == "finished":
            return

        chosen = game.chosen_sentence or game.sentence_choices[0]
        _cleanup_court(game)
        try:
            await bot.edit_message_reply_markup(chat_id=game.chat_id, message_id=sent.message_id, reply_markup=None)
        except TelegramAPIError:
            pass
        await bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"🔨 <b>ПРИГОВОР СУДА SCHOOLVIPS ОГЛАШЁН!</b>\n\n"
                f"⛓ Подсудимый: {def_str}\n"
                f"📜 <b>Мера наказания ({esc(chosen[0])}):</b>\n"
                f"{esc(chosen[1])}\n\n"
                f"<i>Заседание закрыто! ⚖️</i>"
            ),
        )
    except asyncio.CancelledError:
        pass


# ==============================================================================
# Команды !суд и !стоп суд
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп суд", "остановить суд"),
)
async def cmd_stop_court(message: Message, bot: Bot, db: Database, config: Config) -> None:
    if not message.from_user:
        return
    game = _ACTIVE_COURTS.get(message.chat.id)
    if not game:
        await message.reply("ℹ️ Сейчас в беседе нет активного заседания Суда.")
        return
    allowed = (
        message.from_user.id == game.creator_id
        or await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id)
        or await has_permission(bot, db, config, message.chat.id, message.from_user.id, "can_mute")
    )
    if not allowed:
        await message.reply("❌ Остановить заседание может инициатор, модератор или владелец.")
        return

    _cleanup_court(game)
    await message.reply("🛑 Заседание «Суд SchoolVips» досрочно закрыто.")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("суд schoolvips", "суд", "court"),
)
async def cmd_start_court(message: Message, bot: Bot, db: Database) -> None:
    """Открыть набор на ролевую игру «Суд SchoolVips» (!суд)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if message.chat.id in _ACTIVE_COURTS:
        await message.reply("⚖️ Заседание Суда уже идёт в беседе! (Остановить: <code>!стоп суд</code>)")
        return

    gid = secrets.token_hex(4)
    p = CourtPlayer(message.from_user.id, message.from_user.full_name)
    game = CourtGame(
        game_id=gid,
        chat_id=message.chat.id,
        creator_id=message.from_user.id,
        players={p.user_id: p},
        order=[p.user_id],
    )
    me = await bot.get_me()
    sent = await message.reply(
        _render_lobby_text(game),
        reply_markup=_build_lobby_keyboard(game, me.username),
    )
    game.lobby_msg_id = sent.message_id
    _ACTIVE_COURTS[message.chat.id] = game
    _COURT_BY_ID[gid] = game
    game.task = asyncio.create_task(_run_court_loop(bot, db, game), name=f"court_{gid}")


@router.callback_query(F.data.startswith("crt:"))
async def cb_court(callback: CallbackQuery, bot: Bot, db: Database, config: Config) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return
    action, gid = parts[1], parts[2]
    uid = callback.from_user.id

    game = _COURT_BY_ID.get(gid)
    if not game or game.phase == "finished":
        await callback.answer("⚖️ Это заседание уже завершено.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    async with game.lock:
        if game.phase == "finished":
            await callback.answer("Заседание завершено.")
            return

        if action == "join":
            if game.phase != "lobby":
                await callback.answer("Заседание уже началось!", show_alert=True)
                return
            if uid in game.players:
                await callback.answer("Вы уже записаны на заседание!", show_alert=True)
                return
            if len(game.order) >= COURT_MAX_PLAYERS:
                await callback.answer("Зал суда полон!", show_alert=True)
                return
            game.players[uid] = CourtPlayer(uid, callback.from_user.full_name)
            game.order.append(uid)
            me = await bot.get_me()
            try:
                await callback.message.edit_text(
                    _render_lobby_text(game),
                    reply_markup=_build_lobby_keyboard(game, me.username),
                )
            except TelegramBadRequest:
                pass
            if len(game.order) >= COURT_MAX_PLAYERS:
                game.phase_event.set()
            await callback.answer("⚖️ Вы записались на Суд SchoolVips!")
            return

        if action == "start":
            if game.phase != "lobby":
                await callback.answer("Заседание уже идёт!")
                return
            is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
            if uid != game.creator_id and not is_owner:
                await callback.answer("❌ Начать досрочно может только инициатор.", show_alert=True)
                return
            if len(game.order) < COURT_MIN_PLAYERS:
                await callback.answer(f"Нужно минимум {COURT_MIN_PLAYERS} участника!", show_alert=True)
                return
            game.phase_event.set()
            await callback.answer("⚖️ Заседание начинается!")
            return

        if action == "cancel":
            if game.phase != "lobby":
                await callback.answer("Заседание уже идёт!")
                return
            is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
            if uid != game.creator_id and not is_owner:
                await callback.answer("❌ Отменить может только инициатор или владелец.", show_alert=True)
                return
            _cleanup_court(game)
            try:
                await callback.message.edit_text("🚫 Заседание «Суд SchoolVips» отменено.")
            except TelegramBadRequest:
                pass
            await callback.answer("Отменено.")
            return

        if action == "clue":
            p = game.players.get(uid)
            if not p or p.role != "witness":
                await callback.answer("🤫 Секретную улику может смотреть только 🕵️ Свидетель!", show_alert=True)
                return
            await callback.answer(game.witness_clue, show_alert=True)
            return

        if action == "next":
            p = game.players.get(uid)
            allowed_roles = {"judge"}
            if game.phase == "prosecution":
                allowed_roles.add("prosecutor")
            elif game.phase == "defense":
                allowed_roles.update({"defendant", "lawyer"})
            elif game.phase == "witness":
                allowed_roles.add("witness")
            if not p or p.role not in allowed_roles:
                await callback.answer("❌ Завершить текущую речь может выступающий или 👨‍⚖️ Судья.", show_alert=True)
                return
            game.phase_event.set()
            await callback.answer("Переходим к следующему этапу! ✅")
            return

        if action == "vote" and len(parts) == 4:
            if game.phase != "vote":
                await callback.answer("Голосование уже закрыто.")
                return
            choice = parts[3]
            if choice not in ("guilty", "innocent"):
                await callback.answer()
                return
            p = game.players.get(uid)
            # Если в игре >= 4 участников — голосуют Присяжные, Свидетель и Судья (Прокурор/Обвиняемый/Адвокат не голосуют за себя)
            if len(game.order) >= 4 and p and p.role in ("prosecutor", "defendant", "lawyer"):
                await callback.answer("❌ Стороны обвинения и защиты не голосуют за вердикт!", show_alert=True)
                return
            if len(game.order) >= 6 and not p:
                await callback.answer("❌ В этом заседании голосуют присяжные, свидетель и судья!", show_alert=True)
                return

            game.votes[uid] = choice
            try:
                await callback.message.edit_text(
                    _render_vote_text(game),
                    reply_markup=_build_vote_keyboard(game),
                )
            except TelegramBadRequest:
                pass
            await callback.answer("⚖️ Голос: Виновен!" if choice == "guilty" else "🕊 Голос: Невиновен!")
            return

        if action == "sent" and len(parts) == 4 and parts[3].isdigit():
            if game.phase != "sentence":
                await callback.answer("Приговор уже вынесен!")
                return
            judge = _find_by_role(game, "judge")
            if not judge or uid != judge.user_id:
                await callback.answer("❌ Выносить приговор может только 👨‍⚖️ Судья!", show_alert=True)
                return
            idx = int(parts[3])
            if 0 <= idx < len(game.sentence_choices):
                game.chosen_sentence = game.sentence_choices[idx]
                game.phase_event.set()
                await callback.answer("🔨 Приговор утверждён!")
