"""Игра «Блэкджек / 21 очко» (!блэкджек <ставка>, !21 <ставка>) с настраиваемым КД из админ-панели."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.poker_engine import Card, create_shuffled_deck, format_cards
from utils.command_filter import PrefixCommand
from utils.constants import BLACKJACK_MAX_BET, BLACKJACK_MIN_BET, DEFAULT_BLACKJACK_COOLDOWN
from utils.formatting import format_coins, format_duration_ru, user_mention

router = Router(name="blackjack")

BJ_TTL_SECONDS = 240


@dataclass
class BlackjackGame:
    game_id: str
    chat_id: int
    user_id: int
    user_name: str
    bet: int
    deck: list[Card] = field(default_factory=list)
    player_hand: list[Card] = field(default_factory=list)
    dealer_hand: list[Card] = field(default_factory=list)
    updated_at: float = 0.0


_BJ_GAMES: dict[str, BlackjackGame] = {}


def _cleanup_bj() -> None:
    now = time.monotonic()
    stale = [k for k, g in _BJ_GAMES.items() if now - g.updated_at > BJ_TTL_SECONDS]
    for k in stale:
        _BJ_GAMES.pop(k, None)


def calc_blackjack_score(hand: list[Card]) -> int:
    """Точный подсчёт очков в Блэкджеке (тузы автоматически считаются как 11 или 1)."""
    total = 0
    aces = 0
    for c in hand:
        if c.rank == 14:
            aces += 1
            total += 11
        elif c.rank >= 10:
            total += 10
        else:
            total += c.rank
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    return total


def _render_bj_text(game: BlackjackGame, reveal_dealer: bool = False, footer: str | None = None) -> str:
    p_score = calc_blackjack_score(game.player_hand)
    p_cards = format_cards(game.player_hand)

    if reveal_dealer:
        d_score = calc_blackjack_score(game.dealer_hand)
        d_cards = format_cards(game.dealer_hand)
        dealer_line = f"🤖 Дилер: <b>{d_cards}</b> — <b>{d_score}</b> очков"
    else:
        first_val = calc_blackjack_score([game.dealer_hand[0]])
        dealer_line = f"🤖 Дилер: <b>{game.dealer_hand[0]} 🂠</b> — <b>{first_val}+?</b>"

    body_footer = footer or "👇 Выберите действие: взять карту, остановиться или удвоить ставку."
    return (
        f"🃏 <b>Блэкджек (21 очко) — {user_mention(game.user_id, game.user_name)}</b>\n"
        f"💰 Ставка: <b>{format_coins(game.bet)}</b>\n\n"
        f"{dealer_line}\n"
        f"👤 Ваши карты: <b>{p_cards}</b> — <b>{p_score}</b> очков\n\n"
        f"{body_footer}"
    )


def _build_bj_keyboard(game: BlackjackGame, can_double: bool) -> InlineKeyboardMarkup:
    row1 = [
        InlineKeyboardButton(text="🃏 Ещё карту", callback_data=f"bj:hit:{game.game_id}"),
        InlineKeyboardButton(text="✋ Хватит", callback_data=f"bj:stand:{game.game_id}"),
    ]
    rows = [row1]
    if can_double:
        rows.append([
            InlineKeyboardButton(
                text=f"💰 Удвоить (+{game.bet} SV)",
                callback_data=f"bj:dbl:{game.game_id}",
            )
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _finish_bj_dealer_turn(db: Database, game: BlackjackGame) -> str:
    """Ход дилера (добирает до >= 17) и финальный расчёт выигрыша."""
    p_score = calc_blackjack_score(game.player_hand)

    if p_score > 21:
        mem = await db.ensure_member(game.chat_id, game.user_id)
        return (
            f"💥 <b>Перебор ({p_score} очков)!</b> Вы проиграли <b>{format_coins(game.bet)}</b>.\n"
            f"💰 Баланс: <b>{format_coins(mem['balance'])}</b>"
        )

    while calc_blackjack_score(game.dealer_hand) < 17 and game.deck:
        game.dealer_hand.append(game.deck.pop())

    d_score = calc_blackjack_score(game.dealer_hand)
    is_natural_bj = p_score == 21 and len(game.player_hand) == 2
    dealer_natural_bj = d_score == 21 and len(game.dealer_hand) == 2

    if is_natural_bj and not dealer_natural_bj:
        payout = int(round(game.bet * 2.5))
        new_bal = await db.add_balance(game.chat_id, game.user_id, payout)
        await db.add_xp(game.chat_id, game.user_id, 2)
        return (
            f"👑 <b>БЛЭКДЖЕК 21!</b> Выплата ×2.5: <b>+{format_coins(payout)}</b> "
            f"(прибыль +{format_coins(payout - game.bet)}) и <b>+2 XP</b>!\n"
            f"💰 Баланс: <b>{format_coins(new_bal)}</b>"
        )

    if d_score > 21 or p_score > d_score:
        payout = game.bet * 2
        new_bal = await db.add_balance(game.chat_id, game.user_id, payout)
        await db.add_xp(game.chat_id, game.user_id, 2)
        reason = f"у дилера перебор ({d_score})" if d_score > 21 else f"{p_score} против {d_score}"
        return (
            f"🎉 <b>Победа ({reason})!</b> Вы получили <b>{format_coins(payout)}</b> "
            f"(прибыль <b>+{format_coins(game.bet)}</b>) и <b>+2 XP</b>!\n"
            f"💰 Баланс: <b>{format_coins(new_bal)}</b>"
        )

    if p_score == d_score:
        new_bal = await db.add_balance(game.chat_id, game.user_id, game.bet)
        return (
            f"🤝 <b>Ничья ({p_score}:{d_score})!</b> Ставка <b>{format_coins(game.bet)}</b> возвращена.\n"
            f"💰 Баланс: <b>{format_coins(new_bal)}</b>"
        )

    mem = await db.ensure_member(game.chat_id, game.user_id)
    return (
        f"💸 <b>Дилер победил ({d_score} против {p_score})!</b> "
        f"Ставка <b>{format_coins(game.bet)}</b> сгорела.\n"
        f"💰 Баланс: <b>{format_coins(mem['balance'])}</b>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("блэкджек", "блекджек", "21", "очко", "bj", "blackjack"),
)
async def cmd_blackjack(message: Message, cmd_args: str, db: Database) -> None:
    """Начать партию в Блэкджек / 21 очко (!блэкджек <ставка> или !21 <ставка>)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    cd_sec = max(0, int(chat.get("blackjack_cooldown", DEFAULT_BLACKJACK_COOLDOWN)))
    tokens = cmd_args.strip().split()
    if not tokens or not tokens[0].isdigit():
        cd_hint = f"{format_duration_ru(cd_sec)}" if cd_sec > 0 else "без КД"
        await message.reply(
            "🃏 <b>Блэкджек (21 очко)</b>\n\n"
            "<b>Использование:</b> <code>!блэкджек &lt;ставка&gt;</code> или <code>!21 &lt;ставка&gt;</code>\n"
            "<b>Пример:</b> <code>!21 150</code>\n\n"
            f"💰 Ставка: от {BLACKJACK_MIN_BET} до {format_coins(BLACKJACK_MAX_BET)}\n"
            f"🏆 Победа: ×2 • Натуральный Блэкджек (21 с 2 карт): ×2.5\n"
            f"⏳ КД: <b>{cd_hint}</b>"
        )
        return

    bet = int(tokens[0])
    if not (BLACKJACK_MIN_BET <= bet <= BLACKJACK_MAX_BET):
        await message.reply(
            f"❌ Ставка должна быть от <b>{format_coins(BLACKJACK_MIN_BET)}</b> "
            f"до <b>{format_coins(BLACKJACK_MAX_BET)}</b>."
        )
        return

    member = await db.ensure_member(message.chat.id, message.from_user.id)
    now = int(time.time())
    last_bj = int(member.get("last_blackjack_at", 0))
    if cd_sec > 0 and last_bj > 0 and (now - last_bj) < cd_sec:
        rem = cd_sec - (now - last_bj)
        await message.reply(
            f"⏳ Перезарядка Блэкджека! Следующая партия через <b>{format_duration_ru(rem)}</b>."
        )
        return

    if int(member["balance"]) < bet:
        await message.reply(
            f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(member['balance'])}</b>."
        )
        return

    _cleanup_bj()
    await db.add_balance(message.chat.id, message.from_user.id, -bet)
    await db.set_member_fields(message.chat.id, message.from_user.id, last_blackjack_at=now)

    deck = create_shuffled_deck()
    gid = secrets.token_hex(4)
    game = BlackjackGame(
        game_id=gid,
        chat_id=message.chat.id,
        user_id=message.from_user.id,
        user_name=message.from_user.full_name,
        bet=bet,
        deck=deck,
        player_hand=[deck.pop(), deck.pop()],
        dealer_hand=[deck.pop(), deck.pop()],
        updated_at=time.monotonic(),
    )

    # Проверка мгновенного Блэкджека 21 с раздачи
    if calc_blackjack_score(game.player_hand) == 21:
        footer = await _finish_bj_dealer_turn(db, game)
        await message.reply(_render_bj_text(game, reveal_dealer=True, footer=footer))
        return

    _BJ_GAMES[gid] = game
    mem_after = await db.ensure_member(message.chat.id, message.from_user.id)
    can_double = int(mem_after["balance"]) >= bet
    await message.reply(
        _render_bj_text(game, reveal_dealer=False),
        reply_markup=_build_bj_keyboard(game, can_double=can_double),
    )


@router.callback_query(F.data.startswith("bj:"))
async def cb_blackjack(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, gid = parts[1], parts[2]

    _cleanup_bj()
    game = _BJ_GAMES.get(gid)
    if not game:
        await callback.answer("🃏 Партия в Блэкджек уже завершена.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    if callback.from_user.id != game.user_id:
        await callback.answer("❌ Это не ваша партия в Блэкджек!", show_alert=True)
        return

    if action == "hit":
        game.player_hand.append(game.deck.pop())
        game.updated_at = time.monotonic()
        score = calc_blackjack_score(game.player_hand)
        if score >= 21:
            _BJ_GAMES.pop(gid, None)
            footer = await _finish_bj_dealer_turn(db, game)
            await callback.message.edit_text(
                _render_bj_text(game, reveal_dealer=True, footer=footer),
                reply_markup=None,
            )
            await callback.answer("Партия завершена!")
            return

        await callback.message.edit_text(
            _render_bj_text(game, reveal_dealer=False),
            reply_markup=_build_bj_keyboard(game, can_double=False),
        )
        await callback.answer(f"Взяли карту! Очков: {score}")
        return

    if action == "dbl":
        if len(game.player_hand) != 2:
            await callback.answer("Удвоить можно только на первых двух картах!", show_alert=True)
            return
        mem = await db.ensure_member(game.chat_id, game.user_id)
        if int(mem["balance"]) < game.bet:
            await callback.answer(
                f"❌ Недостаточно SV для удвоения (нужно ещё {format_coins(game.bet)}).",
                show_alert=True,
            )
            return
        await db.add_balance(game.chat_id, game.user_id, -game.bet)
        game.bet *= 2
        game.player_hand.append(game.deck.pop())
        _BJ_GAMES.pop(gid, None)
        footer = await _finish_bj_dealer_turn(db, game)
        await callback.message.edit_text(
            _render_bj_text(game, reveal_dealer=True, footer=footer),
            reply_markup=None,
        )
        await callback.answer("💰 Ставка удвоена!")
        return

    if action == "stand":
        _BJ_GAMES.pop(gid, None)
        footer = await _finish_bj_dealer_turn(db, game)
        await callback.message.edit_text(
            _render_bj_text(game, reveal_dealer=True, footer=footer),
            reply_markup=None,
        )
        await callback.answer("Ход дилера завершён!")
