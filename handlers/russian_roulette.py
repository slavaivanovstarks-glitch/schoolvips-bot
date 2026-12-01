"""Игра «Русская рулетка» (!русская рулетка [ставка], !рр [ставка]) для 2–6 игроков с настраиваемым КД."""

from __future__ import annotations

import asyncio
import random
import secrets
import time
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from services.permissions import has_permission, is_chat_owner
from utils.command_filter import PrefixCommand
from utils.constants import (
    DEFAULT_RUSSIAN_ROULETTE_COOLDOWN,
    RUSSIAN_ROULETTE_MAX_BET,
)
from utils.formatting import esc, format_coins, format_duration_ru, user_mention

router = Router(name="russian_roulette")

RR_MIN_PLAYERS = 2
RR_MAX_PLAYERS = 6
RR_CHAMBERS = 6
RR_LOBBY_SECONDS = 60
RR_TURN_SECONDS = 45
RR_WIN_XP = 3


@dataclass
class RRPlayer:
    user_id: int
    full_name: str
    alive: bool = True


@dataclass
class RussianRouletteGame:
    game_id: str
    chat_id: int
    creator_id: int
    bet: int
    pot: int = 0
    phase: str = "lobby"  # lobby, playing, finished
    players: list[RRPlayer] = field(default_factory=list)
    turn_idx: int = 0
    chamber: int = 1       # Текущая камора (1..6)
    bullet_pos: int = 1    # В какой каморе патрон (1..6)
    message_id: int = 0
    last_log: str = "🔫 Барабан заряжен одним патроном и прокручен!"
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None


_ACTIVE_RR: dict[int, RussianRouletteGame] = {}   # chat_id -> game
_RR_BY_ID: dict[str, RussianRouletteGame] = {}    # game_id -> game


def _cleanup_rr(game: RussianRouletteGame) -> None:
    game.phase = "finished"
    if game.task and not game.task.done():
        game.task.cancel()
    if _ACTIVE_RR.get(game.chat_id) is game:
        _ACTIVE_RR.pop(game.chat_id, None)
    _RR_BY_ID.pop(game.game_id, None)


async def _get_rr_cooldown_remaining(db: Database, chat_id: int) -> int:
    chat = await db.ensure_chat(chat_id)
    cd_sec = max(0, int(chat.get("russian_roulette_cooldown", DEFAULT_RUSSIAN_ROULETTE_COOLDOWN)))
    if cd_sec <= 0:
        return 0
    last_ts = int(chat.get("last_russian_roulette_at", 0))
    if last_ts <= 0:
        return 0
    return max(0, cd_sec - (int(time.time()) - last_ts))


async def _mark_rr_cooldown(db: Database, chat_id: int) -> None:
    await db.update_chat_fields(chat_id, last_russian_roulette_at=int(time.time()))


async def _refund_all(db: Database, game: RussianRouletteGame) -> None:
    if game.bet <= 0:
        return
    for p in game.players:
        await db.add_balance(game.chat_id, p.user_id, game.bet)


def _alive_players(game: RussianRouletteGame) -> list[RRPlayer]:
    return [p for p in game.players if p.alive]


def _current_player(game: RussianRouletteGame) -> RRPlayer:
    return game.players[game.turn_idx % len(game.players)]


def _advance_to_next_alive(game: RussianRouletteGame) -> None:
    n = len(game.players)
    for step in range(1, n + 1):
        cand = (game.turn_idx + step) % n
        if game.players[cand].alive:
            game.turn_idx = cand
            return


def _reload_cylinder(game: RussianRouletteGame) -> None:
    game.chamber = 1
    game.bullet_pos = random.randint(1, RR_CHAMBERS)


def _render_lobby_text(game: RussianRouletteGame) -> str:
    bet_str = f"💰 Ставка входа: <b>{format_coins(game.bet)}</b> • Банк: <b>{format_coins(game.pot)}</b>" if game.bet > 0 else "🎮 Режим: <b>дружеский (без ставки, +3 XP победителю)</b>"
    plist = "\n".join(
        f"{i}. {user_mention(p.user_id, p.full_name)}"
        for i, p in enumerate(game.players, start=1)
    )
    return (
        f"🔫 <b>Русская рулетка — Набор игроков!</b>\n\n"
        f"{bet_str}\n"
        f"👥 Участники (<b>{len(game.players)}/{RR_MAX_PLAYERS}</b>, мин. {RR_MIN_PLAYERS}):\n"
        f"{plist}\n\n"
        f"<i>Револьвер на 6 патронов, внутри 1 боевой. Последний выживший забирает весь банк!\n"
        f"⏳ Автостарт через {RR_LOBBY_SECONDS} сек. (или ведущий может нажать «Начать»).</i>"
    )


def _build_lobby_keyboard(game: RussianRouletteGame) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"🔫 Присоединиться ({len(game.players)}/{RR_MAX_PLAYERS})", callback_data=f"rr:join:{game.game_id}")],
        [
            InlineKeyboardButton(text="▶️ Начать игру", callback_data=f"rr:start:{game.game_id}"),
            InlineKeyboardButton(text="❌ Отмена", callback_data=f"rr:cancel:{game.game_id}"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _render_play_text(game: RussianRouletteGame, finished_footer: str | None = None) -> str:
    pot_line = f"💰 Банк: <b>{format_coins(game.pot)}</b>" if game.pot > 0 else "🏆 Награда: <b>+3 XP</b>"
    rem_chambers = RR_CHAMBERS - game.chamber + 1
    plist_lines: list[str] = []
    cur = _current_player(game) if game.players else None
    for p in game.players:
        if not p.alive:
            plist_lines.append(f"💀 <s>{esc(p.full_name)}</s>")
        elif finished_footer is None and cur and p.user_id == cur.user_id:
            plist_lines.append(f"🎯 <b>{user_mention(p.user_id, p.full_name)}</b> <i>(держит револьвер)</i>")
        else:
            plist_lines.append(f"❤️ {esc(p.full_name)}")

    if finished_footer is not None:
        footer = finished_footer
    else:
        footer = (
            f"🥁 В барабане осталось камор: <b>{rem_chambers}/{RR_CHAMBERS}</b> "
            f"(шанс выстрела: <b>1 из {rem_chambers}</b>)\n"
            f"⏳ У игрока <b>{RR_TURN_SECONDS} сек.</b> на ход!"
        )

    return (
        f"🔫 <b>Русская рулетка</b> • {pot_line}\n\n"
        + "\n".join(plist_lines)
        + f"\n\n📜 <i>{game.last_log}</i>\n\n"
        + footer
    )


def _build_play_keyboard(game: RussianRouletteGame) -> InlineKeyboardMarkup:
    rem_chambers = RR_CHAMBERS - game.chamber + 1
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"🔫 Спустить курок (1/{rem_chambers})", callback_data=f"rr:pull:{game.game_id}")],
            [InlineKeyboardButton(text="🔄 Крутануть барабан и выстрелить (1/6)", callback_data=f"rr:spin:{game.game_id}")],
        ]
    )


def _schedule_turn_timeout(bot: Bot, db: Database, game: RussianRouletteGame) -> None:
    if game.task and not game.task.done():
        game.task.cancel()
    expected_uid = _current_player(game).user_id
    expected_chamber = game.chamber
    expected_alive_cnt = len(_alive_players(game))

    async def _turn_timeout() -> None:
        try:
            await asyncio.sleep(RR_TURN_SECONDS)
            async with game.lock:
                if game.phase != "playing":
                    return
                if (
                    _current_player(game).user_id != expected_uid
                    or game.chamber != expected_chamber
                    or len(_alive_players(game)) != expected_alive_cnt
                ):
                    return
                await _execute_shot_locked(bot, db, game, spin=False, auto_timeout=True)
        except asyncio.CancelledError:
            pass

    game.task = asyncio.create_task(_turn_timeout(), name=f"rr_turn_{game.game_id}")


async def _start_rr_game_locked(bot: Bot, db: Database, game: RussianRouletteGame) -> None:
    if game.phase != "lobby":
        return
    if len(game.players) < RR_MIN_PLAYERS:
        await _refund_all(db, game)
        _cleanup_rr(game)
        try:
            await bot.edit_message_text(
                chat_id=game.chat_id,
                message_id=game.message_id,
                text="🚫 <b>Русская рулетка отменена:</b> не набралось минимум 2 игрока. Ставки возвращены.",
            )
        except TelegramAPIError:
            pass
        return

    random.shuffle(game.players)
    game.phase = "playing"
    game.turn_idx = 0
    _reload_cylinder(game)
    game.last_log = "🔫 Барабан заряжен 1 патроном из 6. Игра началась!"

    try:
        await bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.message_id,
            text=_render_play_text(game),
            reply_markup=_build_play_keyboard(game),
        )
    except TelegramAPIError:
        pass
    _schedule_turn_timeout(bot, db, game)


async def _execute_shot_locked(
    bot: Bot,
    db: Database,
    game: RussianRouletteGame,
    spin: bool = False,
    auto_timeout: bool = False,
) -> str:
    """Выполнить выстрел текущего игрока (вызывается строго под game.lock)."""
    actor = _current_player(game)
    if spin:
        _reload_cylinder(game)

    fired = game.chamber == game.bullet_pos
    prefix = "⌛ Время вышло — курок спущен автоматически! " if auto_timeout else ""

    if fired:
        actor.alive = False
        spin_note = " (после прокрутки барабана)" if spin else ""
        game.last_log = f"{prefix}💥 БАХ! {actor.full_name} получил пулю{spin_note} и выбывает!"
        survivors = _alive_players(game)
        if len(survivors) <= 1:
            winner = survivors[0] if survivors else actor
            _cleanup_rr(game)
            await _mark_rr_cooldown(db, game.chat_id)
            await db.add_xp(game.chat_id, winner.user_id, RR_WIN_XP)
            if game.pot > 0:
                await db.add_balance(game.chat_id, winner.user_id, game.pot)
                footer = (
                    f"🏆 <b>Победитель Русской рулетки: {user_mention(winner.user_id, winner.full_name)}!</b>\n"
                    f"💰 Выигрыш банка: <b>+{format_coins(game.pot)}</b> и <b>+{RR_WIN_XP} XP</b>!"
                )
            else:
                footer = (
                    f"🏆 <b>Выживший победитель: {user_mention(winner.user_id, winner.full_name)}!</b> "
                    f"(<b>+{RR_WIN_XP} XP</b>)"
                )
            try:
                await bot.edit_message_text(
                    chat_id=game.chat_id,
                    message_id=game.message_id,
                    text=_render_play_text(game, finished_footer=footer),
                    reply_markup=None,
                )
            except TelegramAPIError:
                pass
            return "💥 БАХ! Игра завершена!"

        # Перезаряжаем барабан для оставшихся игроков
        _reload_cylinder(game)
        game.last_log += " Барабан перезаряжен (1/6)."
        _advance_to_next_alive(game)
        res_note = "💥 БАХ! Вы выбыли!"
    else:
        spin_note = "крутанул барабан и " if spin else ""
        game.last_log = f"{prefix}💨 Щелчок! {actor.full_name} {spin_note}остался в живых!"
        game.chamber += 1
        if game.chamber > RR_CHAMBERS:
            _reload_cylinder(game)
        _advance_to_next_alive(game)
        res_note = "💨 Щелчок! Повезло!"

    try:
        await bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.message_id,
            text=_render_play_text(game),
            reply_markup=_build_play_keyboard(game),
        )
    except TelegramAPIError:
        pass
    _schedule_turn_timeout(bot, db, game)
    return res_note


async def _lobby_timer_worker(bot: Bot, db: Database, game: RussianRouletteGame) -> None:
    try:
        await asyncio.sleep(RR_LOBBY_SECONDS)
        async with game.lock:
            if game.phase == "lobby":
                await _start_rr_game_locked(bot, db, game)
    except asyncio.CancelledError:
        pass


# ==============================================================================
# Команды !русская рулетка и !стоп русская рулетка
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп русская рулетка", "стоп рр", "остановить русскую рулетку"),
)
async def cmd_stop_rr(message: Message, bot: Bot, db: Database, config: Config) -> None:
    if not message.from_user:
        return
    game = _ACTIVE_RR.get(message.chat.id)
    if not game:
        await message.reply("ℹ️ Сейчас в беседе нет активной «Русской рулетки».")
        return

    allowed = (
        message.from_user.id == game.creator_id
        or await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id)
        or await has_permission(bot, db, config, message.chat.id, message.from_user.id, "can_mute")
    )
    if not allowed:
        await message.reply("❌ Остановить игру может её создатель, модератор или владелец.")
        return

    async with game.lock:
        if game.phase == "finished":
            return
        await _refund_all(db, game)
        _cleanup_rr(game)
        await _mark_rr_cooldown(db, message.chat.id)
    try:
        await bot.edit_message_reply_markup(
            chat_id=game.chat_id, message_id=game.message_id, reply_markup=None
        )
    except TelegramAPIError:
        pass
    await message.reply("🛑 Игра «Русская рулетка» остановлена. Все ставки возвращены игрокам.")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("русская рулетка", "рр", "револьвер", "russian roulette"),
)
async def cmd_start_rr(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Создать лобби игры «Русская рулетка» (!русская рулетка [ставка])."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if message.chat.id in _ACTIVE_RR:
        await message.reply(
            "🔫 В беседе уже идёт «Русская рулетка»! Присоединяйтесь выше (или <code>!стоп рр</code>)."
        )
        return

    rem = await _get_rr_cooldown_remaining(db, message.chat.id)
    if rem > 0:
        await message.reply(
            f"⏳ Перезарядка «Русской рулетки»! Новую игру можно запустить через "
            f"<b>{format_duration_ru(rem)}</b>."
        )
        return

    bet = 0
    raw = cmd_args.strip().split()[0] if cmd_args.strip() else ""
    if raw:
        if not raw.isdigit():
            cd_sec = max(0, int(chat.get("russian_roulette_cooldown", DEFAULT_RUSSIAN_ROULETTE_COOLDOWN)))
            cd_hint = format_duration_ru(cd_sec) if cd_sec > 0 else "без КД"
            await message.reply(
                "🔫 <b>Русская рулетка (2–6 игроков)</b>\n\n"
                "<b>Использование:</b> <code>!русская рулетка [ставка]</code> (или <code>!рр [ставка]</code>)\n"
                "<b>Примеры:</b> <code>!рр</code> (без ставки) • <code>!рр 100</code> (ставка 100 SV)\n"
                f"⏳ КД: <b>{cd_hint}</b>"
            )
            return
        bet = int(raw)
        if bet > 0 and not (10 <= bet <= RUSSIAN_ROULETTE_MAX_BET):
            await message.reply(
                f"❌ Ставка должна быть от <b>10 SV</b> до <b>{format_coins(RUSSIAN_ROULETTE_MAX_BET)}</b> (либо без ставки)."
            )
            return

    if bet > 0:
        mem = await db.ensure_member(message.chat.id, message.from_user.id)
        if int(mem["balance"]) < bet:
            await message.reply(
                f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(mem['balance'])}</b>."
            )
            return
        await db.add_balance(message.chat.id, message.from_user.id, -bet)

    gid = secrets.token_hex(4)
    game = RussianRouletteGame(
        game_id=gid,
        chat_id=message.chat.id,
        creator_id=message.from_user.id,
        bet=bet,
        pot=bet,
        players=[RRPlayer(message.from_user.id, message.from_user.full_name)],
    )
    sent = await message.reply(
        _render_lobby_text(game),
        reply_markup=_build_lobby_keyboard(game),
    )
    game.message_id = sent.message_id
    _ACTIVE_RR[message.chat.id] = game
    _RR_BY_ID[gid] = game
    game.task = asyncio.create_task(_lobby_timer_worker(bot, db, game), name=f"rr_lobby_{gid}")


@router.callback_query(F.data.startswith("rr:"))
async def cb_russian_roulette(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, gid = parts[1], parts[2]
    uid = callback.from_user.id

    game = _RR_BY_ID.get(gid)
    if not game or game.phase == "finished":
        await callback.answer("🔫 Эта партия уже завершена.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    async with game.lock:
        if game.phase == "finished":
            await callback.answer("🔫 Партия уже завершена.")
            return

        if action == "join":
            if game.phase != "lobby":
                await callback.answer("Игра уже идёт!", show_alert=True)
                return
            if any(p.user_id == uid for p in game.players):
                await callback.answer("Вы уже в списке участников!", show_alert=True)
                return
            if len(game.players) >= RR_MAX_PLAYERS:
                await callback.answer("Все места заняты!", show_alert=True)
                return
            if game.bet > 0:
                mem = await db.ensure_member(game.chat_id, uid)
                if int(mem["balance"]) < game.bet:
                    await callback.answer(
                        f"❌ Недостаточно SV! Для входа нужно {format_coins(game.bet)}.",
                        show_alert=True,
                    )
                    return
                await db.add_balance(game.chat_id, uid, -game.bet)
                game.pot += game.bet

            game.players.append(RRPlayer(uid, callback.from_user.full_name))
            if len(game.players) >= RR_MAX_PLAYERS:
                await _start_rr_game_locked(bot, db, game)
                await callback.answer("🔫 Стол полон — игра началась!")
                return
            try:
                await callback.message.edit_text(
                    _render_lobby_text(game),
                    reply_markup=_build_lobby_keyboard(game),
                )
            except TelegramBadRequest:
                pass
            await callback.answer("✅ Вы присоединились к Русской рулетке!")
            return

        if action == "start":
            if game.phase != "lobby":
                await callback.answer("Игра уже идёт!")
                return
            is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
            if uid != game.creator_id and not is_owner:
                await callback.answer("❌ Досрочно запустить может только создатель лобби.", show_alert=True)
                return
            if len(game.players) < RR_MIN_PLAYERS:
                await callback.answer(f"Нужно минимум {RR_MIN_PLAYERS} игрока!", show_alert=True)
                return
            await _start_rr_game_locked(bot, db, game)
            await callback.answer("🔫 Барабан запущен!")
            return

        if action == "cancel":
            if game.phase != "lobby":
                await callback.answer("Игра уже началась!")
                return
            is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
            if uid != game.creator_id and not is_owner:
                await callback.answer("❌ Отменить лобби может только создатель или владелец.", show_alert=True)
                return
            await _refund_all(db, game)
            _cleanup_rr(game)
            await _mark_rr_cooldown(db, game.chat_id)
            try:
                await callback.message.edit_text("🚫 Лобби «Русской рулетки» отменено. Ставки возвращены.")
            except TelegramBadRequest:
                pass
            await callback.answer("Отменено.")
            return

        if action in ("pull", "spin"):
            if game.phase != "playing":
                await callback.answer()
                return
            cur = _current_player(game)
            if uid != cur.user_id:
                await callback.answer(f"⏳ Сейчас револьвер у {cur.full_name}!", show_alert=True)
                return
            note = await _execute_shot_locked(bot, db, game, spin=(action == "spin"))
            await callback.answer(note)
