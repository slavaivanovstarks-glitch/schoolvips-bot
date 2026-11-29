"""Игра «Покер» (Техасский Холдем, !покер [ставка]): ставки в банк, 1 победитель забирает всё SV!"""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.poker_engine import (
    Card,
    create_shuffled_deck,
    evaluate_best_hand,
    format_cards,
    hole_tiebreaker,
)
from utils.command_filter import PrefixCommand
from utils.formatting import esc, format_coins, user_mention

router = Router(name="poker")

POKER_MIN_BET = 10
POKER_MAX_BET = 250_000
POKER_MAX_PLAYERS = 6
POKER_LOBBY_SECONDS = 45
POKER_STAGE_SECONDS = 25


@dataclass
class PokerPlayer:
    user_id: int
    full_name: str
    hole_cards: list[Card] = field(default_factory=list)
    contributed: int = 0
    folded: bool = False
    acted: bool = False


@dataclass
class PokerTable:
    table_id: str
    chat_id: int
    message_id: int
    creator_id: int
    ante: int
    pot: int = 0
    phase: str = "lobby"  # lobby -> flop -> turn -> river -> finished
    deck: list[Card] = field(default_factory=list)
    community: list[Card] = field(default_factory=list)
    players: dict[int, PokerPlayer] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    current_round_bet: int = 0
    stage_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None
    created_at: float = 0.0


_ACTIVE_TABLES: dict[int, PokerTable] = {}       # chat_id -> PokerTable
_TABLES_BY_ID: dict[str, PokerTable] = {}        # table_id -> PokerTable


def _active_players(table: PokerTable) -> list[PokerPlayer]:
    return [table.players[uid] for uid in table.order if not table.players[uid].folded]


def _render_lobby(table: PokerTable) -> tuple[str, InlineKeyboardMarkup]:
    plist = "\n".join(
        f"  {i}. {user_mention(p.user_id, p.full_name)} (ставка {format_coins(p.contributed)})"
        for i, p in enumerate((table.players[uid] for uid in table.order), start=1)
    )
    text = (
        f"🃏 <b>Покер (Техасский Холдем) — Набор игроков</b>\n\n"
        f"💰 Ставка входа (анте): <b>{format_coins(table.ante)}</b>\n"
        f"🏦 Текущий банк: <b>{format_coins(table.pot)}</b>\n"
        f"👥 Игроки ({len(table.order)}/{POKER_MAX_PLAYERS}):\n{plist}\n\n"
        f"⏳ Старт автоматически через {POKER_LOBBY_SECONDS} сек. (минимум 2 игрока).\n"
        f"🏆 <i>Только ОДИН победитель заберёт весь банк SV!</i>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🃏 Сесть за стол ({table.ante} SV)",
                    callback_data=f"pkr:join:{table.table_id}",
                )
            ],
            [
                InlineKeyboardButton(text="▶️ Начать сейчас", callback_data=f"pkr:start:{table.table_id}"),
                InlineKeyboardButton(text="❌ Отменить", callback_data=f"pkr:cancel:{table.table_id}"),
            ],
        ]
    )
    return text, kb


def _render_stage(table: PokerTable, stage_title: str) -> tuple[str, InlineKeyboardMarkup]:
    board_str = format_cards(table.community) if table.community else "🂠 🂠 🂠"
    lines = [
        f"🃏 <b>Покер — {stage_title}</b>\n",
        f"🎴 Карты на столе: <b>{board_str}</b>",
        f"🏦 Общий банк: <b>{format_coins(table.pot)}</b>\n",
        "👥 <b>Игроки за столом:</b>",
    ]
    for uid in table.order:
        p = table.players[uid]
        if p.folded:
            status = "🏳️ пас"
        elif p.acted:
            status = "✅ готов"
        else:
            status = "⏳ думает..."
        lines.append(f"• {user_mention(p.user_id, p.full_name)} — {status} (в банке: {p.contributed} SV)")

    raise_amount = max(POKER_MIN_BET, table.ante // 2)
    lines.append(
        f"\n<i>Нажмите «👁 Мои карты», чтобы увидеть свои 2 карты приватно! "
        f"На решение даётся {POKER_STAGE_SECONDS} сек.</i>"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👁 Мои карты (секретно)", callback_data=f"pkr:hand:{table.table_id}")],
            [
                InlineKeyboardButton(text="✅ Чек / Играть", callback_data=f"pkr:chk:{table.table_id}"),
                InlineKeyboardButton(
                    text=f"💰 Докинуть +{raise_amount} SV",
                    callback_data=f"pkr:raise:{table.table_id}",
                ),
            ],
            [InlineKeyboardButton(text="🏳️ Пас (сбросить)", callback_data=f"pkr:fold:{table.table_id}")],
        ]
    )
    return "\n".join(lines), kb


async def _refund_all(db: Database, table: PokerTable) -> None:
    for p in table.players.values():
        if p.contributed > 0:
            await db.add_balance(table.chat_id, p.user_id, p.contributed)
            p.contributed = 0


def _cleanup_table(table: PokerTable) -> None:
    if _ACTIVE_TABLES.get(table.chat_id) is table:
        _ACTIVE_TABLES.pop(table.chat_id, None)
    _TABLES_BY_ID.pop(table.table_id, None)


async def _run_poker_lifecycle(bot: Bot, db: Database, table: PokerTable) -> None:
    """Полный цикл покерного стола: ожидание лобби -> Флоп -> Тёрн -> Ривер -> Вскрытие."""
    try:
        # 1. Ожидание набора игроков
        table.stage_event.clear()
        try:
            await asyncio.wait_for(table.stage_event.wait(), timeout=POKER_LOBBY_SECONDS)
        except asyncio.TimeoutError:
            pass

        if table.phase == "cancelled":
            return

        if len(table.order) < 2:
            await _refund_all(db, table)
            _cleanup_table(table)
            try:
                await bot.edit_message_text(
                    chat_id=table.chat_id,
                    message_id=table.message_id,
                    text="🃏 <b>Покер отменён</b> — не набралось минимум 2 игрока. Ставки возвращены!",
                )
            except TelegramAPIError:
                pass
            return

        # 2. Раздача карт (2 карты каждому + 5 общих в колоде)
        table.deck = create_shuffled_deck()
        for uid in table.order:
            p = table.players[uid]
            p.hole_cards = [table.deck.pop(), table.deck.pop()]
            # Пытаемся продублировать карманные карты в ЛС (если открыто)
            try:
                await bot.send_message(
                    chat_id=uid,
                    text=(
                        f"🃏 <b>Ваши секретные карты в Покере (SchoolVips):</b>\n"
                        f"👉 <b>{format_cards(p.hole_cards)}</b>\n\n"
                        f"<i>Никому не показывайте до вскрытия!</i>"
                    ),
                )
            except TelegramAPIError:
                pass

        # 3. Стадии: Флоп (3 карты) -> Тёрн (+1) -> Ривер (+1)
        stages = [
            ("flop", "Флоп (3 карты)", 3),
            ("turn", "Тёрн (4 карты)", 1),
            ("river", "Ривер (5 карт)", 1),
        ]
        for phase_key, title, draw_count in stages:
            if len(_active_players(table)) <= 1:
                break
            table.phase = phase_key
            for _ in range(draw_count):
                table.community.append(table.deck.pop())
            for p in _active_players(table):
                p.acted = False
            table.stage_event.clear()

            text, kb = _render_stage(table, title)
            try:
                await bot.edit_message_text(
                    chat_id=table.chat_id,
                    message_id=table.message_id,
                    text=text,
                    reply_markup=kb,
                )
            except TelegramAPIError:
                pass

            try:
                await asyncio.wait_for(table.stage_event.wait(), timeout=POKER_STAGE_SECONDS)
            except asyncio.TimeoutError:
                pass

        # 4. Вскрытие (Showdown) — строго ОДИН победитель получает весь банк SV!
        table.phase = "finished"
        # Добираем до 5 общих карт, если все остальные спасовали раньше ривера
        while len(table.community) < 5 and table.deck:
            table.community.append(table.deck.pop())

        remaining = _active_players(table)
        if not remaining:
            remaining = [table.players[table.order[0]]]

        if len(remaining) == 1:
            winner = remaining[0]
            win_reason = "все остальные игроки спасовали!"
            hand_lines = [
                f"• {user_mention(p.user_id, p.full_name)} — "
                f"{'🏳️ пас' if p.folded else f'<b>{format_cards(p.hole_cards)}</b> (победитель)'}"
                for p in (table.players[uid] for uid in table.order)
            ]
        else:
            scored: list[tuple[tuple, PokerPlayer, str]] = []
            for p in remaining:
                score, cname = evaluate_best_hand(p.hole_cards, table.community)
                # Полный ключ с гарантированным тайбрейком, чтобы ВСЕГДА был ровно 1 победитель
                full_key = (score, hole_tiebreaker(p.hole_cards))
                scored.append((full_key, p, cname))
            scored.sort(key=lambda item: item[0], reverse=True)
            winner = scored[0][1]
            win_reason = f"комбинация <b>{esc(scored[0][2])}</b>!"

            score_map = {p.user_id: cname for _, p, cname in scored}
            hand_lines = []
            for uid in table.order:
                p = table.players[uid]
                if p.folded:
                    hand_lines.append(f"• {user_mention(p.user_id, p.full_name)} — 🏳️ <i>пас</i>")
                else:
                    crown = "🏆 " if p.user_id == winner.user_id else ""
                    hand_lines.append(
                        f"• {crown}{user_mention(p.user_id, p.full_name)}: "
                        f"<b>{format_cards(p.hole_cards)}</b> — <i>{esc(score_map[p.user_id])}</i>"
                    )

        # Выплачиваем ВЕСЬ банк ровно ОДНОМУ победителю
        await db.add_balance(table.chat_id, winner.user_id, table.pot)
        await db.add_xp(table.chat_id, winner.user_id, 3)

        result_text = (
            f"🃏 <b>Покер — Вскрытие карт!</b>\n\n"
            f"🎴 Стол: <b>{format_cards(table.community)}</b>\n\n"
            f"📋 <b>Карты игроков:</b>\n" + "\n".join(hand_lines) + "\n\n"
            f"🏆 <b>Победитель:</b> {user_mention(winner.user_id, winner.full_name)}\n"
            f"✨ Победа: {win_reason}\n"
            f"💰 Весь банк <b>+{format_coins(table.pot)}</b> и <b>+3 XP</b> достаётся одному победителю!"
        )
        try:
            await bot.edit_message_text(
                chat_id=table.chat_id,
                message_id=table.message_id,
                text=result_text,
                reply_markup=None,
            )
        except TelegramAPIError:
            await bot.send_message(chat_id=table.chat_id, text=result_text)

    except asyncio.CancelledError:
        raise
    finally:
        _cleanup_table(table)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("покер", "poker"),
)
async def cmd_poker(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Открыть стол для игры в Покер (!покер [ставка SV])."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if message.chat.id in _ACTIVE_TABLES:
        await message.reply("🃏 В беседе уже идёт партия в Покер! Присоединяйтесь к текущему столу.")
        return

    ante = 100
    raw = cmd_args.strip().split()[0] if cmd_args.strip() else ""
    if raw:
        if not raw.isdigit():
            await message.reply(
                "🃏 <b>Использование:</b> <code>!покер [ставка]</code>\n"
                "<b>Пример:</b> <code>!покер 200</code> (по умолчанию 100 SV)"
            )
            return
        ante = int(raw)
        if not (POKER_MIN_BET <= ante <= POKER_MAX_BET):
            await message.reply(
                f"❌ Ставка должна быть от <b>{format_coins(POKER_MIN_BET)}</b> "
                f"до <b>{format_coins(POKER_MAX_BET)}</b>."
            )
            return

    member = await db.ensure_member(message.chat.id, message.from_user.id)
    if int(member["balance"]) < ante:
        await message.reply(
            f"❌ Недостаточно SV-коинов для ставки! Нужно <b>{format_coins(ante)}</b>, "
            f"у вас <b>{format_coins(member['balance'])}</b>."
        )
        return

    # Замораживаем ставку создателя стола в общий банк
    await db.add_balance(message.chat.id, message.from_user.id, -ante)

    tid = secrets.token_hex(4)
    p1 = PokerPlayer(
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
        contributed=ante,
    )
    table = PokerTable(
        table_id=tid,
        chat_id=message.chat.id,
        message_id=0,
        creator_id=message.from_user.id,
        ante=ante,
        pot=ante,
        phase="lobby",
        players={p1.user_id: p1},
        order=[p1.user_id],
        created_at=time.monotonic(),
    )

    text, kb = _render_lobby(table)
    sent = await message.reply(text, reply_markup=kb)
    table.message_id = sent.message_id

    _ACTIVE_TABLES[message.chat.id] = table
    _TABLES_BY_ID[tid] = table
    table.task = asyncio.create_task(_run_poker_lifecycle(bot, db, table), name=f"poker_{tid}")


@router.callback_query(F.data.startswith("pkr:"))
async def cb_poker(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, tid = parts[1], parts[2]

    table = _TABLES_BY_ID.get(tid)
    if not table:
        await callback.answer("🃏 Этот стол покера уже закрыт.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    uid = callback.from_user.id

    # --- Присоединение в лобби ---
    if action == "join":
        if table.phase != "lobby":
            await callback.answer("🃏 Раздача уже началась, присоединиться нельзя!", show_alert=True)
            return
        if uid in table.players:
            await callback.answer("Вы уже сидите за этим столом!", show_alert=True)
            return
        if len(table.order) >= POKER_MAX_PLAYERS:
            await callback.answer(f"За столом максимум {POKER_MAX_PLAYERS} игроков!", show_alert=True)
            return
        mem = await db.ensure_member(table.chat_id, uid)
        if int(mem["balance"]) < table.ante:
            await callback.answer(
                f"❌ Недостаточно SV! Нужно {format_coins(table.ante)}, у вас {format_coins(mem['balance'])}.",
                show_alert=True,
            )
            return

        await db.add_balance(table.chat_id, uid, -table.ante)
        p = PokerPlayer(user_id=uid, full_name=callback.from_user.full_name, contributed=table.ante)
        table.players[uid] = p
        table.order.append(uid)
        table.pot += table.ante

        text, kb = _render_lobby(table)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer(f"🃏 Вы сели за стол! Ставка {format_coins(table.ante)} в банке.")
        if len(table.order) >= POKER_MAX_PLAYERS:
            table.stage_event.set()
        return

    if action == "start":
        if table.phase != "lobby":
            await callback.answer("Игра уже идёт!", show_alert=True)
            return
        if uid != table.creator_id:
            await callback.answer("❌ Запустить раньше может только создатель стола.", show_alert=True)
            return
        if len(table.order) < 2:
            await callback.answer("❌ Нужно минимум 2 игрока для начала раздачи!", show_alert=True)
            return
        table.stage_event.set()
        await callback.answer("🃏 Раздаём карты!")
        return

    if action == "cancel":
        if table.phase != "lobby":
            await callback.answer("❌ Нельзя отменить уже начавшуюся раздачу.", show_alert=True)
            return
        if uid != table.creator_id:
            await callback.answer("❌ Отменить стол может только его создатель.", show_alert=True)
            return
        table.phase = "cancelled"
        table.stage_event.set()
        await _refund_all(db, table)
        _cleanup_table(table)
        try:
            await callback.message.edit_text("🚫 Стол покера отменён. Все ставки возвращены игрокам.")
        except TelegramBadRequest:
            pass
        await callback.answer("Отменено.")
        return

    # --- Действия во время раздачи ---
    player = table.players.get(uid)
    if not player:
        await callback.answer("❌ Вы не участвуете в этой раздаче!", show_alert=True)
        return

    if action == "hand":
        if not player.hole_cards:
            await callback.answer("Карты ещё не розданы!", show_alert=True)
            return
        if len(table.community) >= 3:
            _, cname = evaluate_best_hand(player.hole_cards, table.community)
            combo_hint = f"\nТекущая комбинация: {cname}"
        else:
            combo_hint = ""
        await callback.answer(
            f"🃏 Ваши секретные карты:\n{format_cards(player.hole_cards)}{combo_hint}",
            show_alert=True,
        )
        return

    if table.phase not in ("flop", "turn", "river"):
        await callback.answer()
        return
    if player.folded:
        await callback.answer("Вы уже спасовали в этой раздаче.", show_alert=True)
        return

    stage_titles = {
        "flop": "Флоп (3 карты)",
        "turn": "Тёрн (4 карты)",
        "river": "Ривер (5 карт)",
    }

    if action == "chk":
        player.acted = True
        await callback.answer("✅ Вы продолжаете игру (Чек).")
    elif action == "raise":
        raise_amount = max(POKER_MIN_BET, table.ante // 2)
        mem = await db.ensure_member(table.chat_id, uid)
        if int(mem["balance"]) < raise_amount:
            await callback.answer(
                f"❌ Недостаточно SV для добора (+{format_coins(raise_amount)}).", show_alert=True
            )
            return
        await db.add_balance(table.chat_id, uid, -raise_amount)
        player.contributed += raise_amount
        table.pot += raise_amount
        player.acted = True
        await callback.answer(f"💰 Вы докинули +{format_coins(raise_amount)} в общий банк!")
    elif action == "fold":
        player.folded = True
        player.acted = True
        await callback.answer("🏳️ Вы спасовали.")
    else:
        await callback.answer()
        return

    active = _active_players(table)
    if len(active) <= 1 or all(p.acted for p in active):
        table.stage_event.set()
    else:
        text, kb = _render_stage(table, stage_titles.get(table.phase, "Раздача"))
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
