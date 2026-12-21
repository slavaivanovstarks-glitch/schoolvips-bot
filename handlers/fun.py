"""Система веселья и экономики: !кнб, RP-действия, !вероятность, !награда (+5 XP), !ферма, !баланс."""

from __future__ import annotations

import random
import re
import secrets
import time
from dataclasses import dataclass

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    FARM_COOLDOWN_SECONDS,
    MAGIC_BALL_ANSWERS,
    PET_CATALOG,
    ROULETTE_COOLDOWN_SECONDS,
    ROULETTE_MAX_BET,
    ROULETTE_MIN_BET,
    RP_ACTIONS,
    get_clan_farm_bonus_pct,
)
from utils.formatting import (
    calculate_level,
    esc,
    format_coins,
    format_duration_ru,
    progress_bar,
    user_mention,
)

router = Router(name="fun")

# ==============================================================================
# Камень-Ножницы-Бумага (PvP между участниками)
# ==============================================================================
RPS_TTL_SECONDS = 300
RPS_EMOJI = {"r": "🪨 Камень", "s": "✂️ Ножницы", "p": "📄 Бумага"}
RPS_BEATS = {"r": "s", "s": "p", "p": "r"}


@dataclass
class RPSGame:
    game_id: str
    chat_id: int
    p1_id: int
    p1_name: str
    p2_id: int | None
    p2_name: str | None
    bet: int
    accepted: bool = False
    p1_choice: str | None = None
    p2_choice: str | None = None
    created_at: float = 0.0


_RPS_GAMES: dict[str, RPSGame] = {}


def _cleanup_rps() -> None:
    now = time.monotonic()
    stale = [k for k, g in _RPS_GAMES.items() if now - g.created_at > RPS_TTL_SECONDS]
    for k in stale:
        _RPS_GAMES.pop(k, None)


def _rps_play_keyboard(game_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🪨 Камень", callback_data=f"rps:pick:{game_id}:r"),
                InlineKeyboardButton(text="✂️ Ножницы", callback_data=f"rps:pick:{game_id}:s"),
                InlineKeyboardButton(text="📄 Бумага", callback_data=f"rps:pick:{game_id}:p"),
            ]
        ]
    )


def _rps_playing_text(game: RPSGame) -> str:
    p1_status = "✅ выбрал" if game.p1_choice else "⏳ думает..."
    p2_status = "✅ выбрал" if game.p2_choice else "⏳ думает..."
    bet_line = f"\n💰 Ставка: <b>{format_coins(game.bet)}</b>" if game.bet > 0 else ""
    return (
        f"🎮 <b>Камень — Ножницы — Бумага</b>{bet_line}\n\n"
        f"1️⃣ {user_mention(game.p1_id, game.p1_name)}: {p1_status}\n"
        f"2️⃣ {user_mention(game.p2_id or 0, game.p2_name)}: {p2_status}\n\n"
        f"<i>Нажмите на кнопку ниже — выбор скрыт до конца раунда!</i>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("кнб", "камень ножницы бумага", "rps"),
)
async def cmd_rps(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Вызвать участника (или любого желающего) на игру Камень-Ножницы-Бумага."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)

    # Определяем ставку (если передано число)
    bet = 0
    bet_raw = rest.strip().split()[0] if rest.strip() else ""
    if not bet_raw and target is None and cmd_args.strip().isdigit():
        bet_raw = cmd_args.strip()
    if bet_raw:
        if not bet_raw.isdigit():
            await message.reply(
                "🎮 <b>Использование:</b>\n"
                "• <code>!кнб</code> — открытый вызов любому участнику\n"
                "• <code>!кнб 100</code> — открытый вызов на 100 SV\n"
                "• <code>!кнб @user 50</code> (или ответом) — вызов конкретному игроку"
            )
            return
        bet = int(bet_raw)
        if bet > 1_000_000:
            await message.reply("❌ Слишком большая ставка (максимум 1 000 000 SV).")
            return

    if target:
        if target.user_id == message.from_user.id:
            await message.reply("😄 Нельзя играть в КНБ с самим собой!")
            return
        if target.user_id == bot.id or (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.is_bot
        ):
            await message.reply("🤖 Бот играет только в роли судьи — вызовите реального участника!")
            return

    if bet > 0:
        member = await db.ensure_member(message.chat.id, message.from_user.id)
        if int(member["balance"]) < bet:
            await message.reply(
                f"❌ Недостаточно средств! Ваш баланс: <b>{format_coins(member['balance'])}</b>."
            )
            return

    _cleanup_rps()
    gid = secrets.token_hex(4)
    game = RPSGame(
        game_id=gid,
        chat_id=message.chat.id,
        p1_id=message.from_user.id,
        p1_name=message.from_user.full_name,
        p2_id=target.user_id if target else None,
        p2_name=target.full_name if target else None,
        bet=bet,
        accepted=False,
        created_at=time.monotonic(),
    )
    _RPS_GAMES[gid] = game

    bet_str = f" на ставку <b>{format_coins(bet)}</b>" if bet > 0 else " (без ставки)"
    if target:
        text = (
            f"🎮 <b>Вызов в Камень-Ножницы-Бумага!</b>\n\n"
            f"{user_mention(game.p1_id, game.p1_name)} вызывает "
            f"{user_mention(target.user_id, target.full_name)}{bet_str}!"
        )
    else:
        text = (
            f"🎮 <b>Открытый вызов в Камень-Ножницы-Бумага!</b>\n\n"
            f"{user_mention(game.p1_id, game.p1_name)} ищет соперника{bet_str}!\n"
            f"Нажмите кнопку ниже, чтобы принять дуэль."
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Принять вызов", callback_data=f"rps:acc:{gid}"),
                InlineKeyboardButton(text="❌ Отмена / Отказ", callback_data=f"rps:dec:{gid}"),
            ]
        ]
    )
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("rps:"))
async def cb_rps(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return

    action = parts[1]
    gid = parts[2]
    _cleanup_rps()
    game = _RPS_GAMES.get(gid)
    if not game:
        await callback.answer("⌛ Время этой партии истекло.", show_alert=True)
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
        _RPS_GAMES.pop(gid, None)
        await callback.message.edit_text("🚫 Дуэль в Камень-Ножницы-Бумага отменена.")
        await callback.answer("Отменено.")
        return

    if action == "acc":
        if game.accepted:
            await callback.answer("Игра уже идёт!", show_alert=True)
            return
        if uid == game.p1_id:
            await callback.answer("😄 Нельзя принять собственный вызов!", show_alert=True)
            return
        if game.p2_id is not None and uid != game.p2_id:
            await callback.answer("❌ Этот вызов адресован другому игроку.", show_alert=True)
            return

        # Проверяем баланс обоих игроков при игре на ставку
        if game.bet > 0:
            m1 = await db.ensure_member(game.chat_id, game.p1_id)
            m2 = await db.ensure_member(game.chat_id, uid)
            if int(m1["balance"]) < game.bet:
                _RPS_GAMES.pop(gid, None)
                await callback.message.edit_text("❌ У инициатора уже недостаточно SV-коинов для ставки.")
                await callback.answer()
                return
            if int(m2["balance"]) < game.bet:
                await callback.answer(
                    f"❌ У вас недостаточно средств! Нужно {format_coins(game.bet)}.",
                    show_alert=True,
                )
                return

        game.p2_id = uid
        game.p2_name = callback.from_user.full_name
        game.accepted = True
        game.created_at = time.monotonic()

        await callback.message.edit_text(
            _rps_playing_text(game),
            reply_markup=_rps_play_keyboard(gid),
        )
        await callback.answer("⚔️ Дуэль началась! Сделайте свой выбор.")
        return

    if action == "pick" and len(parts) == 4:
        choice = parts[3]
        if choice not in RPS_EMOJI or not game.accepted:
            await callback.answer()
            return
        if uid == game.p1_id:
            if game.p1_choice is not None:
                await callback.answer("Вы уже сделали свой выбор!", show_alert=True)
                return
            game.p1_choice = choice
        elif uid == game.p2_id:
            if game.p2_choice is not None:
                await callback.answer("Вы уже сделали свой выбор!", show_alert=True)
                return
            game.p2_choice = choice
        else:
            await callback.answer("❌ Вы не участвуете в этой партии!", show_alert=True)
            return

        if not (game.p1_choice and game.p2_choice):
            try:
                await callback.message.edit_text(
                    _rps_playing_text(game),
                    reply_markup=_rps_play_keyboard(gid),
                )
            except TelegramBadRequest:
                pass
            await callback.answer(f"Вы выбрали: {RPS_EMOJI[choice]}. Ждём соперника!")
            return

        # Оба игрока выбрали — подводим итог!
        _RPS_GAMES.pop(gid, None)
        c1, c2 = game.p1_choice, game.p2_choice
        p1_link = user_mention(game.p1_id, game.p1_name)
        p2_link = user_mention(game.p2_id or 0, game.p2_name)

        if c1 == c2:
            outcome = "🤝 <b>Ничья!</b> Ставки остались при игроках."
        elif RPS_BEATS[c1] == c2:
            winner_id, loser_id = game.p1_id, game.p2_id
            winner_link = p1_link
            outcome = await _settle_rps_win(db, game.chat_id, winner_id, loser_id or 0, winner_link, game.bet)
        else:
            winner_id, loser_id = game.p2_id or 0, game.p1_id
            winner_link = p2_link
            outcome = await _settle_rps_win(db, game.chat_id, winner_id, loser_id, winner_link, game.bet)

        await callback.message.edit_text(
            f"🎮 <b>Итоги Камень-Ножницы-Бумага</b>\n\n"
            f"1️⃣ {p1_link}: <b>{RPS_EMOJI[c1]}</b>\n"
            f"2️⃣ {p2_link}: <b>{RPS_EMOJI[c2]}</b>\n\n"
            f"{outcome}"
        )
        await callback.answer("Партия завершена!")


async def _settle_rps_win(
    db: Database, chat_id: int, winner_id: int, loser_id: int, winner_link: str, bet: int
) -> str:
    w_mem = await db.ensure_member(chat_id, winner_id)
    l_mem = await db.ensure_member(chat_id, loser_id)
    await db.set_member_fields(chat_id, winner_id, rps_wins=int(w_mem["rps_wins"]) + 1)
    await db.set_member_fields(chat_id, loser_id, rps_losses=int(l_mem["rps_losses"]) + 1)
    await db.add_xp(chat_id, winner_id, 1)

    if bet > 0:
        transferred = await db.transfer_balance(chat_id, loser_id, winner_id, bet)
        if transferred:
            return (
                f"🏆 Победил(а) {winner_link}!\n"
                f"💰 Выигрыш: <b>+{format_coins(bet)}</b> и <b>+1 XP</b>!"
            )
        return f"🏆 Победил(а) {winner_link}! (+1 XP; перевод ставки не выполнен — недостаточно средств)."
    return f"🏆 Победил(а) {winner_link}! (<b>+1 XP</b>)"


# ==============================================================================
# RP-действия: !ударить, !шлёпнуть, !подарить и расширенный набор Iris
# ==============================================================================
_RANDOM_GIFTS: tuple[str, ...] = (
    "🎁 бесплатный FREE VIP на JB-сервере (в RP)",
    "🍫 большую шоколадку из школьной столовой",
    "🔫 золотой Desert Eagle (в RP)",
    "💐 шикарный букет цветов",
    "🍕 горячую пиццу",
    "🔑 ключ от камеры заключённого",
    "🎧 топовые наушники для CS 1.6",
)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("рп", "рп команды"),
)
async def cmd_rp_list(message: Message) -> None:
    """Список всех RP-действий."""
    cmds = ", ".join(f"<code>!{k}</code>" for k in RP_ACTIONS if k != "шлепнуть")
    await message.reply(
        f"🎭 <b>RP-команды SchoolVips:</b>\n\n"
        f"{cmds}, <code>!подарить</code>\n\n"
        f"📌 Используйте ответом на сообщение участника или через <code>@username</code>.\n"
        f"Можно добавить свою реплику: <code>!ударить за бунт на JB</code>\n"
        f"Для перевода SV-коинов: <code>!подарить 100</code> или <code>!передать 100</code>"
    )


_CURRENCY_UNITS = frozenset({"sv", "св", "монет", "монеты", "монета", "коинов", "коин"})
_PURE_ASCII_INT_RE = re.compile(r"^[0-9]+$")
_LEADING_NUMERIC_RE = re.compile(r"^[^\w\s]*[+-]?\d")
_HAS_DIGIT_RE = re.compile(r"\d")


def classify_gift_argument(rest: str) -> tuple[str, int | None]:
    """
    Классифицировать аргумент команд !подарить / !передать:
    - ("transfer", amount) — строго слитное целое число (и опционально валюта SV)
    - ("invalid", None)    — попытка указать сумму с запятыми, точками, пробелами или знаками
    - ("rp", None)         — обычный текстовый RP-подарок (например «тортик»)
    """
    tokens = (rest or "").strip().split()
    if not tokens:
        return "rp", None

    first = tokens[0]
    first_is_pure_int = bool(_PURE_ASCII_INT_RE.fullmatch(first))

    # 1. Валидная слитная сумма: "1000000" или "1000000 sv"
    if first_is_pure_int and (
        len(tokens) == 1
        or (len(tokens) == 2 and tokens[1].lower() in _CURRENCY_UNITS)
    ):
        return "transfer", int(first)

    # 2. Если аргумент начинается с цифры / знака с цифрой (например "1000,000", "1 000 000", "10000.", "-500")
    if _LEADING_NUMERIC_RE.match(first):
        if not first_is_pure_int:
            return "invalid", None
        # Первое слово — чистые цифры, но после него есть ещё токены:
        # отсекаем пробелы внутри числа ("1 000 000"), знаки ("1000 .", "1000 , 000"), валюту со знаками ("1000 sv.")
        for extra in tokens[1:]:
            extra_clean = extra.lower().rstrip(".,!?;:")
            if _HAS_DIGIT_RE.search(extra):
                return "invalid", None
            if extra_clean in _CURRENCY_UNITS:
                return "invalid", None
            if not extra[0].isalpha():
                return "invalid", None

    # 3. Если указана валюта (например "много sv" или "1000,000 sv")
    for tok in tokens[1:]:
        if tok.lower().rstrip(".,!?;:") in _CURRENCY_UNITS:
            return "invalid", None

    return "rp", None


_INVALID_TRANSFER_FORMAT_MSG = (
    "❌ <b>Некорректный формат суммы!</b>\n"
    "Сумма должна быть написана <b>слитно, только цифрами</b> — без пробелов, запятых, точек и других знаков.\n\n"
    "✅ <b>Правильная форма:</b>\n"
    "• <code>!передать 1000000</code> <i>(ответом на сообщение)</i>\n"
    "• <code>!передать @user 1000000</code>\n"
    "• <code>!подарить 1000000</code> <i>(ответом на сообщение)</i>"
)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("подарить", "подарок"),
)
async def cmd_gift(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """!подарить — подарить RP-подарок или перевести SV-коины другому участнику."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "🎁 Ответьте на сообщение участника или укажите <code>@username</code>:\n"
            "• <code>!подарить тортик</code> — RP-подарок\n"
            "• <code>!подарить 250</code> — перевести 250 SV-коинов"
        )
        return

    if target.user_id == message.from_user.id:
        await message.reply("😄 Самому себе подарки дарить не интересно — порадуйте кого-нибудь из беседы!")
        return

    actor_link = user_mention(message.from_user.id, message.from_user.full_name)
    target_link = user_mention(target.user_id, target.full_name)

    # Проверяем, является ли аргумент суммой валюты (строго слитные цифры, без запятых/точек/пробелов!)
    kind, parsed_amount = classify_gift_argument(rest)
    if kind == "invalid":
        await message.reply(_INVALID_TRANSFER_FORMAT_MSG)
        return

    if kind == "transfer" and parsed_amount is not None:
        amount = parsed_amount
        if amount <= 0:
            await message.reply("❌ Сумма подарка должна быть больше нуля.")
            return
        ok = await db.transfer_balance(message.chat.id, message.from_user.id, target.user_id, amount)
        if not ok:
            mem = await db.ensure_member(message.chat.id, message.from_user.id)
            await message.reply(
                f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(mem['balance'])}</b>."
            )
            return
        await message.reply(
            f"🎁 {actor_link} подарил(а) {target_link} <b>{format_coins(amount)}</b>!"
        )
        return

    gift_desc = esc(rest.strip()) if rest.strip() else random.choice(_RANDOM_GIFTS)
    await message.reply(f"🎁 {actor_link} подарил(а) {target_link}: <b>{gift_desc}</b>!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(*RP_ACTIONS.keys()),
)
async def cmd_rp_action(
    message: Message, cmd_args: str, cmd_matched: str, bot: Bot, db: Database
) -> None:
    """Обработчик RP-команд (!ударить, !шлёпнуть, !обнять, !поцеловать и др.)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        return

    target, comment = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            f"🎭 Ответьте на сообщение участника или укажите <code>@username</code>, чтобы использовать <code>!{esc(cmd_matched)}</code>."
        )
        return

    emoji, template, allow_self = RP_ACTIONS[cmd_matched]
    if target.user_id == message.from_user.id and not allow_self:
        await message.reply("😄 Не стоит делать это с самим собой!")
        return

    actor_link = user_mention(message.from_user.id, message.from_user.full_name)
    target_link = user_mention(target.user_id, target.full_name)
    text = f"{emoji} {template.format(actor=actor_link, target=target_link)}"
    if comment.strip():
        text += f"\n💬 <i>«{esc(comment.strip()[:250])}»</i>"
    await message.reply(text)


# ==============================================================================
# «Какова вероятность, что...» + Iris мини-развлечения (!кто, !выбери, !шар, !кубик)
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("вероятность", "какова вероятность", "шанс", "инфа"),
)
async def cmd_probability(message: Message, cmd_args: str, db: Database) -> None:
    """!вероятность <событие> — узнать вероятность события от 0% до 100%."""
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        return

    question = cmd_args.strip()
    if question.lower().startswith("что "):
        question = question[4:].strip()
    if not question:
        await message.reply(
            "🎲 Напишите событие! <b>Пример:</b> <code>!вероятность что сегодня будет бунт на JB</code>"
        )
        return

    pct = random.randint(0, 100)
    bar = progress_bar(pct, 100, length=10)
    if pct >= 85:
        verdict = "🔥 Почти стопроцентная гарантия!"
    elif pct >= 60:
        verdict = "😎 Весьма высокие шансы!"
    elif pct >= 35:
        verdict = "🤔 Всё зависит от удачи!"
    elif pct >= 15:
        verdict = "😬 Маловероятно, но шанс есть..."
    else:
        verdict = "💀 Почти нереально!"

    await message.reply(
        f"🔮 <b>Вероятность того, что {esc(question)}:</b>\n\n"
        f"<code>[{bar}]</code> <b>{pct}%</b>\n"
        f"<i>{verdict}</i>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("кто"),
    ~F.text.func(lambda t: t.strip().lower() in {"!кто", "!кто я", "!кто админ"}),
)
async def cmd_who(message: Message, cmd_args: str, db: Database) -> None:
    """!кто <текст> — выбрать случайного участника беседы (как в Iris)."""
    if not cmd_args.strip():
        return

    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        return

    chosen = await db.get_random_active_member(message.chat.id)
    if not chosen:
        await message.reply("🤷 Пока мало данных об участниках беседы.")
        return

    uid = int(chosen["user_id"])
    uname = chosen["full_name"] or f"ID {uid}"
    await message.reply(
        f"🎯 Я уверен, что <b>{esc(cmd_args.strip())}</b> — это {user_mention(uid, uname)}!"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("выбери"),
)
async def cmd_choose(message: Message, cmd_args: str, db: Database) -> None:
    """!выбери <А> или <Б> — случайный выбор из вариантов."""
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        return

    parts = [p.strip() for p in cmd_args.split(" или ") if p.strip()]
    if len(parts) < 2:
        await message.reply("📝 <b>Пример:</b> <code>!выбери играть на JB или пойти спать</code>")
        return
    pick = random.choice(parts)
    await message.reply(f"⚖️ Я выбираю: <b>{esc(pick)}</b>!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("шар", "магический шар"),
)
async def cmd_magic_ball(message: Message, cmd_args: str, db: Database) -> None:
    """!шар <вопрос> — магический шар предсказаний."""
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        return
    if not cmd_args.strip():
        await message.reply("🎱 Задайте вопрос! <b>Пример:</b> <code>!шар я стану Саймоном?</code>")
        return
    await message.reply(f"🎱 <b>Шар SchoolVips отвечает:</b>\n{random.choice(MAGIC_BALL_ANSWERS)}")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("кубик", "кости"),
)
async def cmd_dice(message: Message, db: Database) -> None:
    """Бросить игровой кубик Telegram."""
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        return
    await message.reply_dice(emoji="🎲")


# ==============================================================================
# Ежедневная награда (!награда — +5 опыта в день!), !ферма, !баланс, !передать
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("награда", "дейли", "бонус"),
)
async def cmd_daily_reward(message: Message, db: Database) -> None:
    """!награда — ежедневная награда (+5 опыта в день по ТЗ + бонус SV-коинов)."""
    if not message.from_user:
        return

    chat = await db.ensure_chat(message.chat.id)
    member = await db.ensure_member(message.chat.id, message.from_user.id)
    now = int(time.time())
    last_daily = int(member["last_daily_at"])
    cooldown = 86400  # 24 часа

    if last_daily > 0 and (now - last_daily) < cooldown:
        rem = cooldown - (now - last_daily)
        await message.reply(
            f"⏳ Вы уже забирали ежедневную награду!\n"
            f"Следующая награда через: <b>{format_duration_ru(rem)}</b>."
        )
        return

    daily_xp = int(chat["daily_xp"])        # По умолчанию ровно +5 опыта
    daily_coins = int(chat["daily_coins"])  # По умолчанию +50 SV-коинов

    # Серия дней (если забрано в пределах 48 часов с прошлой награды)
    if last_daily > 0 and (now - last_daily) <= 48 * 3600:
        streak = int(member["daily_streak"]) + 1
    else:
        streak = 1

    new_xp, new_level, leveled_up = await db.add_xp(message.chat.id, message.from_user.id, daily_xp)
    new_bal = await db.add_balance(message.chat.id, message.from_user.id, daily_coins)
    await db.set_member_fields(
        message.chat.id,
        message.from_user.id,
        last_daily_at=now,
        daily_streak=streak,
    )

    _, cur_in_lvl, need_lvl = calculate_level(new_xp)
    lvl_up_line = f"\n🎉 <b>Повышение! Вы достигли {new_level} уровня!</b>" if leveled_up else ""

    await message.reply(
        f"🎁 <b>Ежедневная награда получена!</b>\n\n"
        f"✨ Опыт: <b>+{daily_xp} XP</b> (всего: {new_xp} XP)\n"
        f"💰 Валюта: <b>+{format_coins(daily_coins)}</b> (баланс: {format_coins(new_bal)})\n"
        f"🔥 Серия дней: <b>{streak}</b>\n"
        f"⭐ Уровень: <b>{new_level}</b> [{cur_in_lvl}/{need_lvl} XP]{lvl_up_line}"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ферма", "доход", "работать"),
)
async def cmd_farm(message: Message, db: Database) -> None:
    """!ферма — собрать доход SV-коинов раз в 4 часа (+ бонус от питомца, как в Iris)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    member = await db.ensure_member(message.chat.id, message.from_user.id)
    now = int(time.time())
    last_farm = int(member["last_farm_at"])
    if last_farm > 0 and (now - last_farm) < FARM_COOLDOWN_SECONDS:
        rem = FARM_COOLDOWN_SECONDS - (now - last_farm)
        await message.reply(
            f"⏳ Ферма ещё созревает! Приходите через <b>{format_duration_ru(rem)}</b>."
        )
        return

    base_reward = random.randint(35, 80)
    pet = await db.get_pet(message.chat.id, message.from_user.id)
    pet_bonus = 0
    pet_line = ""
    if pet:
        species = PET_CATALOG.get(pet["species_id"])
        base_inc = species.base_income if species else 20
        pet_bonus = int((base_inc * 0.4) + int(pet["level"]) * 8)
        pet_emoji = species.emoji if species else "🐾"
        pet_line = f"\n{pet_emoji} Бонус питомца ({esc(pet['nickname'])}, ур. {pet['level']}): <b>+{format_coins(pet_bonus)}</b>"

    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    clan_bonus = 0
    clan_line = ""
    if clan:
        pct = get_clan_farm_bonus_pct(int(clan["level"]))
        if pct > 0:
            clan_bonus = max(1, int(round(base_reward * pct / 100.0)))
            clan_line = f"\n🏴 Бонус клана «{esc(clan['name'])}» (+{pct}%): <b>+{format_coins(clan_bonus)}</b>"

    total = base_reward + pet_bonus + clan_bonus
    new_bal = await db.add_balance(message.chat.id, message.from_user.id, total)
    await db.set_member_fields(message.chat.id, message.from_user.id, last_farm_at=now)

    await message.reply(
        f"🌾 <b>Сбор дохода на ферме SchoolVips!</b>\n\n"
        f"💵 Базовый доход: <b>+{format_coins(base_reward)}</b>{pet_line}{clan_line}\n"
        f"💰 Итого: <b>+{format_coins(total)}</b> (баланс: {format_coins(new_bal)})"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("баланс", "кошелёк", "кошелек", "монеты"),
)
async def cmd_balance(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Посмотреть баланс SV-коинов и уровень."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name

    member = await db.ensure_member(message.chat.id, uid)
    level, cur_xp, need_xp = calculate_level(int(member["xp"]))
    await message.reply(
        f"💳 <b>Кошелёк {user_mention(uid, uname)}</b>\n\n"
        f"💰 Баланс: <b>{format_coins(member['balance'])}</b>\n"
        f"⭐ Уровень: <b>{level}</b> ({member['xp']} XP — {cur_xp}/{need_xp})\n\n"
        f"<i>Заработать: <code>!награда</code>, <code>!ферма</code>, <code>!кнб</code>, прогулка с <code>!питомец</code></i>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("передать", "перевести"),
)
async def cmd_transfer(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """!передать <сумма> — перевести SV-коины другому участнику."""
    if not message.from_user:
        return
    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "💸 <b>Использование:</b> ответьте на сообщение или укажите <code>@username</code> и сумму.\n"
            "<b>Пример:</b> <code>!передать 10000</code> (ответом) или <code>!передать @user 150</code>"
        )
        return

    kind, parsed_amount = classify_gift_argument(rest)
    if kind != "transfer" or parsed_amount is None:
        await message.reply(_INVALID_TRANSFER_FORMAT_MSG)
        return

    if target.user_id == message.from_user.id:
        await message.reply("😄 Нельзя перевести монеты самому себе.")
        return

    amount = parsed_amount
    if amount <= 0:
        await message.reply("❌ Сумма должна быть больше нуля.")
        return

    ok = await db.transfer_balance(message.chat.id, message.from_user.id, target.user_id, amount)
    if not ok:
        mem = await db.ensure_member(message.chat.id, message.from_user.id)
        await message.reply(
            f"❌ Недостаточно средств! Ваш баланс: <b>{format_coins(mem['balance'])}</b>."
        )
        return

    await message.reply(
        f"💸 {user_mention(message.from_user.id, message.from_user.full_name)} перевёл(а) "
        f"<b>{format_coins(amount)}</b> участнику {user_mention(target.user_id, target.full_name)}!"
    )


# ==============================================================================
# Рулетка (!рулетка <ставка> [красное|черное|зеленое|0-36]) с КД против спама
# ==============================================================================
_RED_NUMBERS = frozenset({
    1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36
})


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("рулетка", "roulette"),
)
async def cmd_roulette(message: Message, cmd_args: str, db: Database) -> None:
    """
    !рулетка <ставка> [красное | чёрное | зелёное | число 0-36]
    Игрок либо теряет ставку, либо выигрывает с множителем. Защищена КД (60 сек).
    """
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    tokens = cmd_args.strip().split()
    if not tokens or not tokens[0].isdigit():
        await message.reply(
            "🎰 <b>Рулетка SchoolVips</b>\n\n"
            "<b>Использование:</b>\n"
            "• <code>!рулетка 100</code> — классическое вращение (проигрыш или ×1.5 / ×2 / ×3 / ×5)\n"
            "• <code>!рулетка 100 красное</code> / <code>черное</code> — удвоение ставки (×2)\n"
            "• <code>!рулетка 100 зеленое</code> — выпадение 0 (×14!)\n"
            "• <code>!рулетка 100 17</code> — ставка на точное число 0–36 (×12!)\n\n"
            f"⏳ <i>Перезарядка (КД): {ROULETTE_COOLDOWN_SECONDS} сек. • "
            f"Ставка: от {ROULETTE_MIN_BET} до {format_coins(ROULETTE_MAX_BET)}</i>"
        )
        return

    bet = int(tokens[0])
    if not (ROULETTE_MIN_BET <= bet <= ROULETTE_MAX_BET):
        await message.reply(
            f"❌ Ставка должна быть от <b>{format_coins(ROULETTE_MIN_BET)}</b> "
            f"до <b>{format_coins(ROULETTE_MAX_BET)}</b>."
        )
        return

    member = await db.ensure_member(message.chat.id, message.from_user.id)
    now = int(time.time())
    last_spin = int(member.get("last_roulette_at", 0))
    if last_spin > 0 and (now - last_spin) < ROULETTE_COOLDOWN_SECONDS:
        rem = ROULETTE_COOLDOWN_SECONDS - (now - last_spin)
        await message.reply(
            f"⏳ Рулетка ещё крутится! Подождите <b>{format_duration_ru(rem)}</b> перед следующей ставкой."
        )
        return

    if int(member["balance"]) < bet:
        await message.reply(
            f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(member['balance'])}</b>."
        )
        return

    mode = tokens[1].lower() if len(tokens) > 1 else ""
    # Списываем ставку и ставим КД
    await db.add_balance(message.chat.id, message.from_user.id, -bet)
    await db.set_member_fields(message.chat.id, message.from_user.id, last_roulette_at=now)

    actor_link = user_mention(message.from_user.id, message.from_user.full_name)

    # Режим 1: классическая рулетка без указания сектора (проигрыш или множитель с надбавкой)
    if not mode:
        roll = random.random()
        if roll < 0.50:
            mult = 0.0
            sector_label = "💀 Пустой сектор"
        elif roll < 0.80:
            mult = 1.5
            sector_label = "🍀 Бронзовый сектор (×1.5)"
        elif roll < 0.94:
            mult = 2.0
            sector_label = "🔥 Серебряный сектор (×2.0)"
        elif roll < 0.99:
            mult = 3.0
            sector_label = "💎 Золотой сектор (×3.0)"
        else:
            mult = 5.0
            sector_label = "👑 ДЖЕКПОТ SchoolVips (×5.0)"

        payout = int(round(bet * mult))
        if payout > 0:
            new_bal = await db.add_balance(message.chat.id, message.from_user.id, payout)
            profit = payout - bet
            await message.reply(
                f"🎰 <b>Рулетка SchoolVips</b> — {actor_link}\n\n"
                f"🎯 Выпало: <b>{sector_label}</b>\n"
                f"🎉 Вы выиграли <b>{format_coins(payout)}</b> (чистая надбавка: <b>+{format_coins(profit)}</b>)!\n"
                f"💰 Баланс: <b>{format_coins(new_bal)}</b>"
            )
        else:
            mem_after = await db.ensure_member(message.chat.id, message.from_user.id)
            await message.reply(
                f"🎰 <b>Рулетка SchoolVips</b> — {actor_link}\n\n"
                f"🎯 Выпало: <b>{sector_label}</b>\n"
                f"💸 Вы потеряли ставку <b>{format_coins(bet)}</b>. Повезёт в следующий раз!\n"
                f"💰 Баланс: <b>{format_coins(mem_after['balance'])}</b>"
            )
        return

    # Режим 2: европейская рулетка (0–36: красное / чёрное / зелёное / точное число)
    choice_type: str | None = None
    choice_num: int | None = None
    if mode in ("красное", "красный", "к", "red"):
        choice_type = "red"
        choice_label = "🔴 Красное"
    elif mode in ("черное", "чёрное", "черный", "чёрный", "ч", "black"):
        choice_type = "black"
        choice_label = "⚫ Чёрное"
    elif mode in ("зеленое", "зелёное", "зеленый", "зелёный", "з", "зеро", "green"):
        choice_type = "green"
        choice_label = "🟢 Зелёное (0)"
    elif mode.isdigit() and 0 <= int(mode) <= 36:
        choice_type = "number"
        choice_num = int(mode)
        choice_label = f"🎯 Число {choice_num}"
    else:
        # Некорректный сектор — возвращаем ставку и сбрасываем КД
        await db.add_balance(message.chat.id, message.from_user.id, bet)
        await db.set_member_fields(message.chat.id, message.from_user.id, last_roulette_at=last_spin)
        await message.reply(
            "❌ Неизвестный сектор! Доступно: <code>красное</code>, <code>черное</code>, "
            "<code>зеленое</code>, число <code>0–36</code> или просто <code>!рулетка 100</code>."
        )
        return

    rolled = random.randint(0, 36)
    if rolled == 0:
        rolled_color = "green"
        rolled_badge = "🟢 0 (Зелёное)"
    elif rolled in _RED_NUMBERS:
        rolled_color = "red"
        rolled_badge = f"🔴 {rolled} (Красное)"
    else:
        rolled_color = "black"
        rolled_badge = f"⚫ {rolled} (Чёрное)"

    mult = 0
    if choice_type == "red" and rolled_color == "red":
        mult = 2
    elif choice_type == "black" and rolled_color == "black":
        mult = 2
    elif choice_type == "green" and rolled_color == "green":
        mult = 14
    elif choice_type == "number" and rolled == choice_num:
        mult = 12

    if mult > 0:
        payout = bet * mult
        profit = payout - bet
        new_bal = await db.add_balance(message.chat.id, message.from_user.id, payout)
        await message.reply(
            f"🎰 <b>Рулетка SchoolVips</b> — {actor_link}\n\n"
            f"📌 Ставка: <b>{format_coins(bet)}</b> на <b>{choice_label}</b>\n"
            f"🎡 Шарик остановился на: <b>{rolled_badge}</b>\n"
            f"🎉 Победа (×{mult})! Вы получили <b>{format_coins(payout)}</b> "
            f"(надбавка <b>+{format_coins(profit)}</b>)!\n"
            f"💰 Баланс: <b>{format_coins(new_bal)}</b>"
        )
    else:
        mem_after = await db.ensure_member(message.chat.id, message.from_user.id)
        await message.reply(
            f"🎰 <b>Рулетка SchoolVips</b> — {actor_link}\n\n"
            f"📌 Ставка: <b>{format_coins(bet)}</b> на <b>{choice_label}</b>\n"
            f"🎡 Шарик остановился на: <b>{rolled_badge}</b>\n"
            f"💸 Ставка <b>{format_coins(bet)}</b> сгорела.\n"
            f"💰 Баланс: <b>{format_coins(mem_after['balance'])}</b>"
        )
