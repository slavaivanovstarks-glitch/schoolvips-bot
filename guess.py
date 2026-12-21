"""Игра «Угадайка от 1 до 10» (!угадайка <ставка> [число]) — выигрыш ×1.5."""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from utils.command_filter import PrefixCommand
from utils.constants import GUESS_MAX_BET, GUESS_MIN_BET, GUESS_MULTIPLIER
from utils.formatting import format_coins, user_mention

router = Router(name="guess")

_NUM_EMOJIS = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟")
_GUESS_TTL_SECONDS = 300


@dataclass
class GuessGame:
    game_id: str
    chat_id: int
    user_id: int
    user_name: str
    bet: int
    secret_number: int
    created_at: float


_GUESS_GAMES: dict[str, GuessGame] = {}


def calc_guess_payout(bet: int) -> int:
    """Рассчитать сумму возврата при выигрыше (коэффициент ×1.5: 50 SV -> 75 SV)."""
    return int(round(bet * GUESS_MULTIPLIER))


def _cleanup_stale_guess_games() -> None:
    now = time.monotonic()
    stale = [k for k, g in _GUESS_GAMES.items() if now - g.created_at > _GUESS_TTL_SECONDS]
    for k in stale:
        _GUESS_GAMES.pop(k, None)


def _guess_keyboard(game_id: str) -> InlineKeyboardMarkup:
    row1 = [
        InlineKeyboardButton(text=_NUM_EMOJIS[i], callback_data=f"gs:{game_id}:{i + 1}")
        for i in range(5)
    ]
    row2 = [
        InlineKeyboardButton(text=_NUM_EMOJIS[i], callback_data=f"gs:{game_id}:{i + 1}")
        for i in range(5, 10)
    ]
    return InlineKeyboardMarkup(inline_keyboard=[row1, row2])


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("угадайка", "угадай", "угадать число"),
)
async def cmd_guess_game(message: Message, cmd_args: str, db: Database) -> None:
    """!угадайка <ставка> [число 1–10] — угадай загаданное число от 1 до 10 (выигрыш ×1.5)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    tokens = cmd_args.strip().split()
    if not tokens or not tokens[0].isdigit():
        await message.reply(
            "🔢 <b>Угадайка от 1 до 10</b>\n\n"
            "Бот загадывает число от <b>1</b> до <b>10</b>.\n"
            "• Угадал — получаешь обратно <b>×1.5</b> от ставки (например, поставил <code>50 SV</code> → получил <code>75 SV</code>)!\n"
            "• Не угадал — ставка сгорает.\n\n"
            "<b>Использование:</b>\n"
            "• <code>!угадайка 50</code> — выбрать число кнопками\n"
            "• <code>!угадайка 50 7</code> — сразу поставить на число 7\n"
            f"<i>Ставка: от {format_coins(GUESS_MIN_BET)} до {format_coins(GUESS_MAX_BET)}</i>"
        )
        return

    bet = int(tokens[0])
    if not (GUESS_MIN_BET <= bet <= GUESS_MAX_BET):
        await message.reply(
            f"❌ Ставка должна быть от <b>{format_coins(GUESS_MIN_BET)}</b> "
            f"до <b>{format_coins(GUESS_MAX_BET)}</b>."
        )
        return

    instant_guess: int | None = None
    if len(tokens) >= 2:
        if not tokens[1].isdigit() or not (1 <= int(tokens[1]) <= 10):
            await message.reply("❌ Укажите целое число от <b>1</b> до <b>10</b>! Пример: <code>!угадайка 50 7</code>")
            return
        instant_guess = int(tokens[1])

    uid = message.from_user.id
    uname = message.from_user.full_name
    member = await db.ensure_member(message.chat.id, uid)
    if int(member["balance"]) < bet:
        await message.reply(
            f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(member['balance'])}</b>."
        )
        return

    # Списываем ставку
    await db.add_balance(message.chat.id, uid, -bet)
    secret_num = random.randint(1, 10)
    payout = calc_guess_payout(bet)
    actor_link = user_mention(uid, uname)

    # Быстрый режим (!угадайка 50 7)
    if instant_guess is not None:
        if instant_guess == secret_num:
            new_bal = await db.add_balance(message.chat.id, uid, payout)
            await db.add_xp(message.chat.id, uid, 2)
            profit = payout - bet
            await message.reply(
                f"🔢 <b>Угадайка (1–10)</b> — {actor_link}\n\n"
                f"🎯 Ваш выбор: <b>{instant_guess}</b> • Загаданное число: <b>{secret_num}</b>\n"
                f"🎉 <b>УГАДАЛ(А)!</b> Коэффициент <b>×1.5</b>!\n"
                f"💰 Вы получили: <b>{format_coins(payout)}</b> (чистая прибыль: <b>+{format_coins(profit)}</b>) + <b>2 XP</b>\n"
                f"💳 Баланс: <b>{format_coins(new_bal)}</b>"
            )
        else:
            mem_after = await db.ensure_member(message.chat.id, uid)
            await message.reply(
                f"🔢 <b>Угадайка (1–10)</b> — {actor_link}\n\n"
                f"🎯 Ваш выбор: <b>{instant_guess}</b> • Бот загадал: <b>{secret_num}</b>\n"
                f"💸 Не угадал(а)! Ставка <b>{format_coins(bet)}</b> сгорела.\n"
                f"💳 Баланс: <b>{format_coins(mem_after['balance'])}</b>"
            )
        return

    # Интерактивный режим с кнопками 1..10
    _cleanup_stale_guess_games()
    gid = secrets.token_hex(4)
    _GUESS_GAMES[gid] = GuessGame(
        game_id=gid,
        chat_id=message.chat.id,
        user_id=uid,
        user_name=uname,
        bet=bet,
        secret_number=secret_num,
        created_at=time.monotonic(),
    )
    await message.reply(
        f"🔢 <b>Угадайка от 1 до 10</b> — {actor_link}\n\n"
        f"💰 Ставка: <b>{format_coins(bet)}</b>\n"
        f"🏆 Возможный выигрыш (×1.5): <b>{format_coins(payout)}</b>\n\n"
        f"<i>Я загадал число от 1 до 10. Выберите свой вариант на кнопках ниже!</i>",
        reply_markup=_guess_keyboard(gid),
    )


@router.callback_query(F.data.startswith("gs:"))
async def cb_guess_pick(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        return
    gid = parts[1]
    pick = int(parts[2])

    game = _GUESS_GAMES.get(gid)
    if not game:
        await callback.answer("Эта партия уже завершена или истекла.", show_alert=True)
        return
    if callback.from_user.id != game.user_id:
        await callback.answer("Это не ваша игра! Запустите свою командой !угадайка <ставка>", show_alert=True)
        return

    # Сразу удаляем из словаря — защита от двойного клика
    _GUESS_GAMES.pop(gid, None)

    actor_link = user_mention(game.user_id, game.user_name)
    if pick == game.secret_number:
        payout = calc_guess_payout(game.bet)
        profit = payout - game.bet
        new_bal = await db.add_balance(game.chat_id, game.user_id, payout)
        await db.add_xp(game.chat_id, game.user_id, 2)
        text = (
            f"🔢 <b>Угадайка (1–10)</b> — {actor_link}\n\n"
            f"🎯 Ваш выбор: <b>{pick}</b> • Загаданное число: <b>{game.secret_number}</b>\n"
            f"🎉 <b>УГАДАЛ(А)!</b> Коэффициент <b>×1.5</b>!\n"
            f"💰 Вы получили: <b>{format_coins(payout)}</b> (чистая прибыль: <b>+{format_coins(profit)}</b>) + <b>2 XP</b>\n"
            f"💳 Баланс: <b>{format_coins(new_bal)}</b>"
        )
        await callback.answer(f"🎉 Победа! +{format_coins(payout)}")
    else:
        mem_after = await db.ensure_member(game.chat_id, game.user_id)
        text = (
            f"🔢 <b>Угадайка (1–10)</b> — {actor_link}\n\n"
            f"🎯 Ваш выбор: <b>{pick}</b> • Бот загадал: <b>{game.secret_number}</b>\n"
            f"💸 Не угадал(а)! Ставка <b>{format_coins(game.bet)}</b> сгорела.\n"
            f"💳 Баланс: <b>{format_coins(mem_after['balance'])}</b>"
        )
        await callback.answer(f"Мимо! Загаданное число: {game.secret_number}")

    try:
        await callback.message.edit_text(text)
    except TelegramBadRequest:
        pass
