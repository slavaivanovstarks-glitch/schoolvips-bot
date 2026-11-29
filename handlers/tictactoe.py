"""Игра «Крестики-нолики» (!крестики / !крестики нолики / !кн) для 2 участников."""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.formatting import format_coins, user_mention

router = Router(name="tictactoe")

TTT_TTL_SECONDS = 300  # 5 минут на партию / ход
WIN_LINES: tuple[tuple[int, int, int], ...] = (
    (0, 1, 2),
    (3, 4, 5),
    (6, 7, 8),
    (0, 3, 6),
    (1, 4, 7),
    (2, 5, 8),
    (0, 4, 8),
    (2, 4, 6),
)

SYMBOLS = {"X": "❌", "O": "⭕", "": "⬜"}


@dataclass
class TTTGame:
    game_id: str
    chat_id: int
    p1_id: int
    p1_name: str
    p2_id: int | None
    p2_name: str | None
    bet: int = 0
    started: bool = False
    # После старта x_id играет за ❌ и ходит первым, o_id играет за ⭕
    x_id: int = 0
    x_name: str = ""
    o_id: int = 0
    o_name: str = ""
    turn: str = "X"
    board: list[str] = field(default_factory=lambda: [""] * 9)
    updated_at: float = 0.0


_TTT_GAMES: dict[str, TTTGame] = {}


def _cleanup_ttt() -> None:
    now = time.monotonic()
    stale = [gid for gid, g in _TTT_GAMES.items() if now - g.updated_at > TTT_TTL_SECONDS]
    for gid in stale:
        _TTT_GAMES.pop(gid, None)


def check_ttt_winner(board: list[str]) -> str | None:
    """Вернуть 'X', 'O', 'DRAW' или None, если партия продолжается."""
    for a, b, c in WIN_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    if all(cell != "" for cell in board):
        return "DRAW"
    return None


def _build_board_keyboard(game: TTTGame, finished: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for r in range(3):
        row_btns: list[InlineKeyboardButton] = []
        for c in range(3):
            idx = r * 3 + c
            cell = game.board[idx]
            cb = "ttt:noop" if (finished or cell != "") else f"ttt:mv:{game.game_id}:{idx}"
            row_btns.append(InlineKeyboardButton(text=SYMBOLS[cell], callback_data=cb))
        rows.append(row_btns)
    if not finished:
        rows.append([
            InlineKeyboardButton(text="🏳️ Сдаться", callback_data=f"ttt:sur:{game.game_id}")
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _render_game_text(game: TTTGame, footer: str | None = None) -> str:
    x_link = user_mention(game.x_id, game.x_name)
    o_link = user_mention(game.o_id, game.o_name)
    bet_line = f"\n💰 Ставка: <b>{format_coins(game.bet)}</b>" if game.bet > 0 else ""

    if footer is None:
        cur_link = x_link if game.turn == "X" else o_link
        cur_sym = SYMBOLS[game.turn]
        footer = f"👉 Сейчас ходит: {cur_sym} {cur_link}"

    return (
        f"⭕❌ <b>Крестики-нолики SchoolVips</b>{bet_line}\n\n"
        f"❌ Крестики: {x_link}\n"
        f"⭕ Нолики: {o_link}\n\n"
        f"{footer}"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("крестики нолики", "крестики-нолики", "крестики", "кн", "ttt"),
)
async def cmd_tictactoe(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Создать партию в Крестики-нолики (2 игрока, по желанию на ставку SV)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)

    bet = 0
    rest_tokens = rest.strip().split()
    bet_raw = rest_tokens[0] if rest_tokens else ""
    if not bet_raw and target is None and cmd_args.strip().isdigit():
        bet_raw = cmd_args.strip()
    if bet_raw:
        if not bet_raw.isdigit():
            await message.reply(
                "⭕❌ <b>Использование:</b>\n"
                "• <code>!крестики</code> — открытый вызов любому участнику\n"
                "• <code>!крестики 100</code> — открытый вызов на 100 SV\n"
                "• <code>!крестики @user [ставка]</code> (или ответом) — вызов конкретному игроку"
            )
            return
        bet = int(bet_raw)
        if bet > 500_000:
            await message.reply("❌ Слишком большая ставка (максимум 500 000 SV).")
            return

    if target:
        if target.user_id == message.from_user.id:
            await message.reply("😄 Нельзя играть в Крестики-нолики с самим собой!")
            return
        if target.user_id == bot.id or (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.is_bot
        ):
            await message.reply("🤖 Вызовите реального участника беседы!")
            return

    if bet > 0:
        mem = await db.ensure_member(message.chat.id, message.from_user.id)
        if int(mem["balance"]) < bet:
            await message.reply(
                f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(mem['balance'])}</b>."
            )
            return

    _cleanup_ttt()
    gid = secrets.token_hex(4)
    game = TTTGame(
        game_id=gid,
        chat_id=message.chat.id,
        p1_id=message.from_user.id,
        p1_name=message.from_user.full_name,
        p2_id=target.user_id if target else None,
        p2_name=target.full_name if target else None,
        bet=bet,
        started=False,
        updated_at=time.monotonic(),
    )
    _TTT_GAMES[gid] = game

    bet_str = f" на <b>{format_coins(bet)}</b>" if bet > 0 else " (без ставки)"
    if target:
        text = (
            f"⭕❌ <b>Вызов в Крестики-нолики!</b>\n\n"
            f"{user_mention(game.p1_id, game.p1_name)} вызывает "
            f"{user_mention(target.user_id, target.full_name)}{bet_str}!"
        )
    else:
        text = (
            f"⭕❌ <b>Открытый вызов в Крестики-нолики!</b>\n\n"
            f"{user_mention(game.p1_id, game.p1_name)} ждёт соперника{bet_str}!\n"
            f"Нажмите кнопку ниже, чтобы начать партию."
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Принять игру", callback_data=f"ttt:acc:{gid}"),
                InlineKeyboardButton(text="❌ Отмена / Отказ", callback_data=f"ttt:dec:{gid}"),
            ]
        ]
    )
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("ttt:"))
async def cb_tictactoe(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    if callback.data == "ttt:noop":
        await callback.answer()
        return

    parts = callback.data.split(":")
    if len(parts) < 3:
        return
    action, gid = parts[1], parts[2]

    _cleanup_ttt()
    game = _TTT_GAMES.get(gid)
    if not game:
        await callback.answer("⌛ Партия уже завершена или истекло время.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    uid = callback.from_user.id

    if action == "dec":
        if uid not in (game.p1_id, game.p2_id):
            await callback.answer("❌ Вы не участник этого вызова.", show_alert=True)
            return
        _TTT_GAMES.pop(gid, None)
        await callback.message.edit_text("🚫 Партия в Крестики-нолики отменена.")
        await callback.answer("Отменено.")
        return

    if action == "acc":
        if game.started:
            await callback.answer("Игра уже началась!", show_alert=True)
            return
        if uid == game.p1_id:
            await callback.answer("😄 Нельзя принять собственный вызов!", show_alert=True)
            return
        if game.p2_id is not None and uid != game.p2_id:
            await callback.answer("❌ Этот вызов адресован другому участнику.", show_alert=True)
            return

        if game.bet > 0:
            m1 = await db.ensure_member(game.chat_id, game.p1_id)
            m2 = await db.ensure_member(game.chat_id, uid)
            if int(m1["balance"]) < game.bet:
                _TTT_GAMES.pop(gid, None)
                await callback.message.edit_text("❌ У создателя игры уже недостаточно SV для ставки.")
                await callback.answer()
                return
            if int(m2["balance"]) < game.bet:
                await callback.answer(
                    f"❌ У вас недостаточно SV! Нужно {format_coins(game.bet)}.", show_alert=True
                )
                return

        game.p2_id = uid
        game.p2_name = callback.from_user.full_name
        game.started = True
        game.updated_at = time.monotonic()

        # Случайно выбираем, кто играет за ❌ (ходит первым), а кто за ⭕
        if random.choice([True, False]):
            game.x_id, game.x_name = game.p1_id, game.p1_name
            game.o_id, game.o_name = game.p2_id, game.p2_name
        else:
            game.x_id, game.x_name = game.p2_id, game.p2_name
            game.o_id, game.o_name = game.p1_id, game.p1_name
        game.turn = "X"

        await callback.message.edit_text(
            _render_game_text(game),
            reply_markup=_build_board_keyboard(game, finished=False),
        )
        await callback.answer("⭕❌ Игра началась! Первыми ходят ❌ Крестики.")
        return

    if action == "sur":
        if uid not in (game.x_id, game.o_id):
            await callback.answer("❌ Вы не участвуете в этой партии!", show_alert=True)
            return
        _TTT_GAMES.pop(gid, None)
        winner_id, winner_name = (
            (game.o_id, game.o_name) if uid == game.x_id else (game.x_id, game.x_name)
        )
        loser_id = uid
        win_note = await _settle_ttt_win(db, game.chat_id, winner_id, loser_id, winner_name, game.bet)
        await callback.message.edit_text(
            _render_game_text(game, footer=f"🏳️ Соперник сдался!\n{win_note}"),
            reply_markup=_build_board_keyboard(game, finished=True),
        )
        await callback.answer("Вы сдались.")
        return

    if action == "mv" and len(parts) == 4:
        if not game.started:
            await callback.answer()
            return
        expected_uid = game.x_id if game.turn == "X" else game.o_id
        if uid not in (game.x_id, game.o_id):
            await callback.answer("❌ Вы не участвуете в этой партии!", show_alert=True)
            return
        if uid != expected_uid:
            await callback.answer("⏳ Сейчас ход соперника! Подождите своей очереди.", show_alert=True)
            return

        idx = int(parts[3])
        if not (0 <= idx < 9) or game.board[idx] != "":
            await callback.answer("❌ Эта клетка уже занята!", show_alert=True)
            return

        game.board[idx] = game.turn
        game.updated_at = time.monotonic()

        result = check_ttt_winner(game.board)
        if result is None:
            game.turn = "O" if game.turn == "X" else "X"
            try:
                await callback.message.edit_text(
                    _render_game_text(game),
                    reply_markup=_build_board_keyboard(game, finished=False),
                )
            except TelegramBadRequest:
                pass
            await callback.answer("Ход сделан!")
            return

        _TTT_GAMES.pop(gid, None)
        if result == "DRAW":
            footer = "🤝 <b>Ничья!</b> Поле полностью заполнено, ставки остались у игроков."
        else:
            winner_id, winner_name = (
                (game.x_id, game.x_name) if result == "X" else (game.o_id, game.o_name)
            )
            loser_id = game.o_id if result == "X" else game.x_id
            footer = await _settle_ttt_win(db, game.chat_id, winner_id, loser_id, winner_name, game.bet)

        await callback.message.edit_text(
            _render_game_text(game, footer=footer),
            reply_markup=_build_board_keyboard(game, finished=True),
        )
        await callback.answer("Партия завершена!")


async def _settle_ttt_win(
    db: Database, chat_id: int, winner_id: int, loser_id: int, winner_name: str, bet: int
) -> str:
    await db.add_xp(chat_id, winner_id, 2)
    w_link = user_mention(winner_id, winner_name)
    if bet > 0:
        ok = await db.transfer_balance(chat_id, loser_id, winner_id, bet)
        if ok:
            return (
                f"🏆 <b>Победил(а) {w_link}!</b>\n"
                f"💰 Выигрыш: <b>+{format_coins(bet)}</b> и <b>+2 XP</b>!"
            )
        return f"🏆 <b>Победил(а) {w_link}!</b> (+2 XP; перевод ставки не выполнен — недостаточно SV)."
    return f"🏆 <b>Победил(а) {w_link}!</b> (<b>+2 XP</b>)"
