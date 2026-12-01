"""Игра «Сапёр на ставки» (!сапёр <ставка> [мин]) с настраиваемым КД в админ-панели."""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass, field

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from utils.command_filter import PrefixCommand
from utils.constants import (
    DEFAULT_MINES_COOLDOWN,
    MINES_MAX_BET,
    MINES_MIN_BET,
)
from utils.formatting import format_coins, format_duration_ru, user_mention

router = Router(name="mines")

GRID_SIDE = 4
TOTAL_CELLS = GRID_SIDE * GRID_SIDE  # 16 клеток (4×4)
DEFAULT_MINES_COUNT = 3
MIN_MINES_COUNT = 1
MAX_MINES_COUNT = 12
MINES_TTL_SECONDS = 300


@dataclass
class MinesGame:
    game_id: str
    chat_id: int
    user_id: int
    user_name: str
    bet: int
    mines_count: int
    mines: set[int] = field(default_factory=set)
    opened: set[int] = field(default_factory=set)
    updated_at: float = 0.0


_MINES_GAMES: dict[str, MinesGame] = {}


def _cleanup_mines() -> None:
    now = time.monotonic()
    stale = [k for k, g in _MINES_GAMES.items() if now - g.updated_at > MINES_TTL_SECONDS]
    for k in stale:
        _MINES_GAMES.pop(k, None)


def calc_mines_multiplier(
    total_cells: int, mines_count: int, opened_safe: int
) -> float:
    """Честный прогрессивный множитель «Сапёра» по числу открытых безопасных клеток."""
    if opened_safe <= 0:
        return 1.0
    safe_total = total_cells - mines_count
    if opened_safe > safe_total or safe_total <= 0:
        return 1.0
    prob = 1.0
    for i in range(opened_safe):
        prob *= (safe_total - i) / (total_cells - i)
    if prob <= 0:
        return 1.0
    raw = round(0.96 / prob, 2)
    return max(1.05, raw)


def _format_revealed_grid(game: MinesGame, exploded_idx: int | None = None) -> str:
    """Отрисовать итоговую карту 4×4 в тексте после окончания партии."""
    lines: list[str] = []
    for r in range(GRID_SIDE):
        row_cells: list[str] = []
        for c in range(GRID_SIDE):
            idx = r * GRID_SIDE + c
            if idx == exploded_idx:
                row_cells.append("💥")
            elif idx in game.mines:
                row_cells.append("💣")
            elif idx in game.opened:
                row_cells.append("💎")
            else:
                row_cells.append("⬜")
        lines.append(" ".join(row_cells))
    return "\n".join(lines)


def _render_mines_text(
    game: MinesGame,
    finished_footer: str | None = None,
    exploded_idx: int | None = None,
) -> str:
    opened_cnt = len(game.opened)
    safe_total = TOTAL_CELLS - game.mines_count
    mult = calc_mines_multiplier(TOTAL_CELLS, game.mines_count, opened_cnt)
    payout = int(round(game.bet * mult)) if opened_cnt > 0 else 0

    if finished_footer is not None:
        board_str = _format_revealed_grid(game, exploded_idx=exploded_idx)
        return (
            f"💣 <b>Сапёр 4×4 — {user_mention(game.user_id, game.user_name)}</b>\n"
            f"💰 Ставка: <b>{format_coins(game.bet)}</b> • 💣 Мин: <b>{game.mines_count}</b>\n\n"
            f"{board_str}\n\n"
            f"{finished_footer}"
        )

    next_mult = (
        calc_mines_multiplier(TOTAL_CELLS, game.mines_count, opened_cnt + 1)
        if opened_cnt < safe_total
        else mult
    )
    status_line = (
        f"💎 Открыто: <b>{opened_cnt}/{safe_total}</b> • Множитель: <b>×{mult:.2f}</b> "
        f"(сейчас: <b>{format_coins(payout)}</b>)\n"
        f"➡️ Следующая клетка: <b>×{next_mult:.2f}</b>"
        if opened_cnt > 0
        else f"🎯 Откройте безопасную клетку (следующий множитель: <b>×{next_mult:.2f}</b>)!"
    )
    return (
        f"💣 <b>Сапёр 4×4 — {user_mention(game.user_id, game.user_name)}</b>\n"
        f"💰 Ставка: <b>{format_coins(game.bet)}</b> • 💣 Мин на поле: <b>{game.mines_count}</b>\n\n"
        f"{status_line}\n\n"
        f"<i>Нажимайте на клетки — открывайте 💎 алмазы и забирайте выигрыш, пока не попали на 💣 мину!</i>"
    )


def _build_mines_keyboard(game: MinesGame) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for r in range(GRID_SIDE):
        row: list[InlineKeyboardButton] = []
        for c in range(GRID_SIDE):
            idx = r * GRID_SIDE + c
            if idx in game.opened:
                row.append(InlineKeyboardButton(text="💎", callback_data=f"mn:o:{game.game_id}:{idx}"))
            else:
                row.append(InlineKeyboardButton(text="⬜", callback_data=f"mn:o:{game.game_id}:{idx}"))
        rows.append(row)

    opened_cnt = len(game.opened)
    if opened_cnt > 0:
        mult = calc_mines_multiplier(TOTAL_CELLS, game.mines_count, opened_cnt)
        payout = int(round(game.bet * mult))
        rows.append([
            InlineKeyboardButton(
                text=f"💰 Забрать {format_coins(payout)} (×{mult:.2f})",
                callback_data=f"mn:c:{game.game_id}",
            )
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("сапёр", "сапер", "мины", "mines"),
)
async def cmd_mines(message: Message, cmd_args: str, db: Database) -> None:
    """Начать партию в «Сапёр на ставки» (!сапёр <ставка> [мин])."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    cd_sec = max(0, int(chat.get("mines_cooldown", DEFAULT_MINES_COOLDOWN)))
    tokens = cmd_args.strip().split()
    if not tokens or not tokens[0].isdigit():
        cd_hint = format_duration_ru(cd_sec) if cd_sec > 0 else "без КД"
        await message.reply(
            "💣 <b>Сапёр на ставки (поле 4×4)</b>\n\n"
            "<b>Использование:</b> <code>!сапёр &lt;ставка&gt; [кол-во мин 1-12]</code>\n"
            "<b>Примеры:</b> <code>!сапёр 100</code> (3 мины) • <code>!сапёр 200 5</code> (5 мин)\n\n"
            f"💰 Ставка: от {MINES_MIN_BET} до {format_coins(MINES_MAX_BET)}\n"
            f"💎 Чем больше мин и открытых клеток — тем выше множитель!\n"
            f"⏳ КД: <b>{cd_hint}</b>"
        )
        return

    bet = int(tokens[0])
    if not (MINES_MIN_BET <= bet <= MINES_MAX_BET):
        await message.reply(
            f"❌ Ставка должна быть от <b>{format_coins(MINES_MIN_BET)}</b> "
            f"до <b>{format_coins(MINES_MAX_BET)}</b>."
        )
        return

    mines_count = DEFAULT_MINES_COUNT
    if len(tokens) >= 2:
        if not tokens[1].isdigit() or not (MIN_MINES_COUNT <= int(tokens[1]) <= MAX_MINES_COUNT):
            await message.reply(
                f"❌ Количество мин должно быть от <b>{MIN_MINES_COUNT}</b> до <b>{MAX_MINES_COUNT}</b>."
            )
            return
        mines_count = int(tokens[1])

    member = await db.ensure_member(message.chat.id, message.from_user.id)
    now = int(time.time())
    last_mines = int(member.get("last_mines_at", 0))
    if cd_sec > 0 and last_mines > 0 and (now - last_mines) < cd_sec:
        rem = cd_sec - (now - last_mines)
        await message.reply(
            f"⏳ Перезарядка Сапёра! Следующая партия через <b>{format_duration_ru(rem)}</b>."
        )
        return

    if int(member["balance"]) < bet:
        await message.reply(
            f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(member['balance'])}</b>."
        )
        return

    _cleanup_mines()
    await db.add_balance(message.chat.id, message.from_user.id, -bet)
    await db.set_member_fields(message.chat.id, message.from_user.id, last_mines_at=now)

    gid = secrets.token_hex(4)
    mines_positions = set(random.sample(range(TOTAL_CELLS), mines_count))
    game = MinesGame(
        game_id=gid,
        chat_id=message.chat.id,
        user_id=message.from_user.id,
        user_name=message.from_user.full_name,
        bet=bet,
        mines_count=mines_count,
        mines=mines_positions,
        updated_at=time.monotonic(),
    )
    _MINES_GAMES[gid] = game

    await message.reply(
        _render_mines_text(game),
        reply_markup=_build_mines_keyboard(game),
    )


@router.callback_query(F.data.startswith("mn:"))
async def cb_mines(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return
    action, gid = parts[1], parts[2]

    _cleanup_mines()
    game = _MINES_GAMES.get(gid)
    if not game:
        await callback.answer("💣 Эта партия в Сапёр уже завершена.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    if callback.from_user.id != game.user_id:
        await callback.answer("❌ Это не ваша партия в Сапёр!", show_alert=True)
        return

    if action == "c":
        if not game.opened:
            await callback.answer("Сначала откройте хотя бы одну клетку!", show_alert=True)
            return
        _MINES_GAMES.pop(gid, None)
        mult = calc_mines_multiplier(TOTAL_CELLS, game.mines_count, len(game.opened))
        payout = int(round(game.bet * mult))
        profit = payout - game.bet
        new_bal = await db.add_balance(game.chat_id, game.user_id, payout)
        await db.add_xp(game.chat_id, game.user_id, 2)
        footer = (
            f"💰 <b>Выигрыш забран (×{mult:.2f})!</b> Получено <b>{format_coins(payout)}</b> "
            f"(прибыль <b>+{format_coins(max(0, profit))}</b>) и <b>+2 XP</b>!\n"
            f"💳 Баланс: <b>{format_coins(new_bal)}</b>"
        )
        await callback.message.edit_text(
            _render_mines_text(game, finished_footer=footer),
            reply_markup=None,
        )
        await callback.answer(f"💰 Забрали {format_coins(payout)}!")
        return

    if action == "o" and len(parts) == 4 and parts[3].isdigit():
        idx = int(parts[3])
        if not (0 <= idx < TOTAL_CELLS):
            await callback.answer()
            return
        if idx in game.opened:
            await callback.answer("💎 Эта клетка уже открыта!")
            return

        game.updated_at = time.monotonic()

        # Попал на мину!
        if idx in game.mines:
            _MINES_GAMES.pop(gid, None)
            mem = await db.ensure_member(game.chat_id, game.user_id)
            footer = (
                f"💥 <b>БАБАХ! Вы подорвались на мине!</b>\n"
                f"💸 Ставка <b>{format_coins(game.bet)}</b> сгорела.\n"
                f"💳 Баланс: <b>{format_coins(mem['balance'])}</b>"
            )
            await callback.message.edit_text(
                _render_mines_text(game, finished_footer=footer, exploded_idx=idx),
                reply_markup=None,
            )
            await callback.answer("💥 Мина!", show_alert=False)
            return

        # Безопасная клетка!
        game.opened.add(idx)
        safe_total = TOTAL_CELLS - game.mines_count
        mult = calc_mines_multiplier(TOTAL_CELLS, game.mines_count, len(game.opened))

        # Все безопасные клетки открыты -> автоматический джекпот!
        if len(game.opened) >= safe_total:
            _MINES_GAMES.pop(gid, None)
            payout = int(round(game.bet * mult))
            new_bal = await db.add_balance(game.chat_id, game.user_id, payout)
            await db.add_xp(game.chat_id, game.user_id, 3)
            footer = (
                f"👑 <b>ПОЛЕ ПОЛНОСТЬЮ РАЗМИНИРОВАНО (×{mult:.2f})!</b>\n"
                f"💰 Выигрыш: <b>{format_coins(payout)}</b> и <b>+3 XP</b>!\n"
                f"💳 Баланс: <b>{format_coins(new_bal)}</b>"
            )
            await callback.message.edit_text(
                _render_mines_text(game, finished_footer=footer),
                reply_markup=None,
            )
            await callback.answer("👑 Все алмазы найдены!")
            return

        try:
            await callback.message.edit_text(
                _render_mines_text(game),
                reply_markup=_build_mines_keyboard(game),
            )
        except TelegramBadRequest:
            pass
        await callback.answer(f"💎 Чисто! Множитель: ×{mult:.2f}")
