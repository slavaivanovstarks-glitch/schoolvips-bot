"""Игра «Дуэль на диглах» (!дуэль [@user] [ставка]) — перестрелка 1 на 1 в стиле CS 1.6."""

from __future__ import annotations

import random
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
from utils.formatting import format_coins, progress_bar, user_mention

router = Router(name="duel")

DUEL_TTL_SECONDS = 300


@dataclass
class DeagleDuel:
    duel_id: str
    chat_id: int
    p1_id: int
    p1_name: str
    p2_id: int | None
    p2_name: str | None
    bet: int = 0
    started: bool = False
    turn_uid: int = 0
    hp1: int = 100
    hp2: int = 100
    shield1: bool = False
    shield2: bool = False
    last_log: str = "🔫 Дуэлянты вышли на центр карты с Desert Eagle!"
    updated_at: float = 0.0


_DUELS: dict[str, DeagleDuel] = {}


def _cleanup_duels() -> None:
    now = time.monotonic()
    stale = [k for k, d in _DUELS.items() if now - d.updated_at > DUEL_TTL_SECONDS]
    for k in stale:
        _DUELS.pop(k, None)


def _render_duel_text(duel: DeagleDuel, finished_footer: str | None = None) -> str:
    p1_link = user_mention(duel.p1_id, duel.p1_name)
    p2_link = user_mention(duel.p2_id or 0, duel.p2_name)
    bet_line = f"\n💰 Ставка: <b>{format_coins(duel.bet)}</b>" if duel.bet > 0 else ""
    sh1 = " 🛡" if duel.shield1 else ""
    sh2 = " 🛡" if duel.shield2 else ""

    if finished_footer is None:
        turn_link = p1_link if duel.turn_uid == duel.p1_id else p2_link
        footer = f"👉 Ваш ход: {turn_link}"
    else:
        footer = finished_footer

    return (
        f"🔫 <b>Дуэль на диглах (Desert Eagle)</b>{bet_line}\n\n"
        f"1️⃣ {p1_link}{sh1}\n"
        f"   ❤️ <code>[{progress_bar(duel.hp1, 100, 10)}]</code> <b>{duel.hp1}/100 HP</b>\n"
        f"2️⃣ {p2_link}{sh2}\n"
        f"   ❤️ <code>[{progress_bar(duel.hp2, 100, 10)}]</code> <b>{duel.hp2}/100 HP</b>\n\n"
        f"📜 <i>{duel.last_log}</i>\n\n"
        f"{footer}"
    )


def _build_duel_keyboard(duel_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎯 В тело (75%)", callback_data=f"dl:body:{duel_id}"),
                InlineKeyboardButton(text="💀 В голову (38%)", callback_data=f"dl:head:{duel_id}"),
            ],
            [
                InlineKeyboardButton(text="🛡 Укрытие + Аптечка", callback_data=f"dl:heal:{duel_id}"),
                InlineKeyboardButton(text="🏳️ Сдаться", callback_data=f"dl:sur:{duel_id}"),
            ],
        ]
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("дуэль на диглах", "дуэль", "дигл", "duel"),
)
async def cmd_deagle_duel(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Бросить вызов на Дуэль на диглах (!дуэль [@user] [ставка])."""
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
                "🔫 <b>Дуэль на диглах — Использование:</b>\n"
                "• <code>!дуэль</code> — открытый вызов любому участнику\n"
                "• <code>!дуэль 100</code> — открытый вызов на 100 SV\n"
                "• <code>!дуэль @user [ставка]</code> (или ответом) — вызов конкретному игроку"
            )
            return
        bet = int(bet_raw)
        if bet > 500_000:
            await message.reply("❌ Слишком большая ставка (максимум 500 000 SV).")
            return

    if target:
        if target.user_id == message.from_user.id:
            await message.reply("😄 Нельзя стреляться на диглах с самим собой!")
            return
        if target.user_id == bot.id or (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.is_bot
        ):
            await message.reply("🤖 Вызовите реального игрока из беседы!")
            return

    if bet > 0:
        mem = await db.ensure_member(message.chat.id, message.from_user.id)
        if int(mem["balance"]) < bet:
            await message.reply(
                f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(mem['balance'])}</b>."
            )
            return

    _cleanup_duels()
    did = secrets.token_hex(4)
    duel = DeagleDuel(
        duel_id=did,
        chat_id=message.chat.id,
        p1_id=message.from_user.id,
        p1_name=message.from_user.full_name,
        p2_id=target.user_id if target else None,
        p2_name=target.full_name if target else None,
        bet=bet,
        started=False,
        updated_at=time.monotonic(),
    )
    _DUELS[did] = duel

    bet_str = f" на <b>{format_coins(bet)}</b>" if bet > 0 else " (без ставки)"
    if target:
        text = (
            f"🔫 <b>Вызов на Дуэль на диглах!</b>\n\n"
            f"{user_mention(duel.p1_id, duel.p1_name)} вызывает "
            f"{user_mention(target.user_id, target.full_name)} на перестрелку{bet_str}!"
        )
    else:
        text = (
            f"🔫 <b>Открытый вызов на Дуэль на диглах!</b>\n\n"
            f"{user_mention(duel.p1_id, duel.p1_name)} зарядил Desert Eagle и ждёт соперника{bet_str}!"
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔫 Принять дуэль", callback_data=f"dl:acc:{did}"),
                InlineKeyboardButton(text="❌ Отмена / Отказ", callback_data=f"dl:dec:{did}"),
            ]
        ]
    )
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("dl:"))
async def cb_duel(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, did = parts[1], parts[2]

    _cleanup_duels()
    duel = _DUELS.get(did)
    if not duel:
        await callback.answer("⌛ Дуэль уже завершена или время вышло.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    uid = callback.from_user.id

    if action == "dec":
        if uid not in (duel.p1_id, duel.p2_id):
            await callback.answer("❌ Вы не участник этого вызова.", show_alert=True)
            return
        _DUELS.pop(did, None)
        await callback.message.edit_text("🚫 Дуэль на диглах отменена.")
        await callback.answer("Отменено.")
        return

    if action == "acc":
        if duel.started:
            await callback.answer("Дуэль уже идёт!", show_alert=True)
            return
        if uid == duel.p1_id:
            await callback.answer("😄 Нельзя принять свой собственный вызов!", show_alert=True)
            return
        if duel.p2_id is not None and uid != duel.p2_id:
            await callback.answer("❌ Этот вызов адресован другому игроку.", show_alert=True)
            return

        if duel.bet > 0:
            m1 = await db.ensure_member(duel.chat_id, duel.p1_id)
            m2 = await db.ensure_member(duel.chat_id, uid)
            if int(m1["balance"]) < duel.bet:
                _DUELS.pop(did, None)
                await callback.message.edit_text("❌ У инициатора уже недостаточно SV для ставки.")
                await callback.answer()
                return
            if int(m2["balance"]) < duel.bet:
                await callback.answer(
                    f"❌ Недостаточно SV! Нужно {format_coins(duel.bet)}.", show_alert=True
                )
                return

        duel.p2_id = uid
        duel.p2_name = callback.from_user.full_name
        duel.started = True
        duel.turn_uid = random.choice([duel.p1_id, duel.p2_id])
        duel.updated_at = time.monotonic()

        await callback.message.edit_text(
            _render_duel_text(duel),
            reply_markup=_build_duel_keyboard(did),
        )
        await callback.answer("🔫 Бой начался! Стреляйте по очереди!")
        return

    if not duel.started:
        await callback.answer()
        return

    if uid not in (duel.p1_id, duel.p2_id):
        await callback.answer("❌ Вы не участвуете в этой дуэли!", show_alert=True)
        return

    if action == "sur":
        _DUELS.pop(did, None)
        winner_id, winner_name = (
            (duel.p2_id or 0, duel.p2_name or "")
            if uid == duel.p1_id
            else (duel.p1_id, duel.p1_name)
        )
        duel.last_log = f"🏳️ {callback.from_user.full_name} бросил дигл и сдался!"
        footer = await _settle_duel_win(db, duel.chat_id, winner_id, uid, winner_name, duel.bet)
        await callback.message.edit_text(_render_duel_text(duel, finished_footer=footer))
        await callback.answer("Вы сдались.")
        return

    if uid != duel.turn_uid:
        await callback.answer("⏳ Сейчас ход соперника!", show_alert=True)
        return

    is_p1 = uid == duel.p1_id
    actor_name = duel.p1_name if is_p1 else (duel.p2_name or "Игрок")
    target_name = (duel.p2_name or "Игрок") if is_p1 else duel.p1_name
    target_shield = duel.shield2 if is_p1 else duel.shield1

    if action == "body":
        if random.random() < 0.75:
            dmg = random.randint(25, 38)
            if target_shield:
                dmg = max(10, int(round(dmg * 0.6)))
                if is_p1:
                    duel.shield2 = False
                else:
                    duel.shield1 = False
                duel.last_log = f"💥 {actor_name} попал в корпус {target_name} (через укрытие): -{dmg} HP!"
            else:
                duel.last_log = f"💥 {actor_name} точно попал из Deagle в корпус {target_name}: -{dmg} HP!"
            if is_p1:
                duel.hp2 = max(0, duel.hp2 - dmg)
            else:
                duel.hp1 = max(0, duel.hp1 - dmg)
        else:
            duel.last_log = f"💨 {actor_name} выстрелил в корпус, но {target_name} ловко увернулся!"

    elif action == "head":
        if random.random() < 0.38:
            dmg = random.randint(55, 75)
            if target_shield:
                dmg = max(25, int(round(dmg * 0.65)))
                if is_p1:
                    duel.shield2 = False
                else:
                    duel.shield1 = False
                duel.last_log = f"💀 {actor_name} пробил укрытие ХЕДШОТОМ по {target_name}: -{dmg} HP!"
            else:
                duel.last_log = f"💀 ХЕДШОТ! {actor_name} снёс {target_name} выстрелом в голову: -{dmg} HP!"
            if is_p1:
                duel.hp2 = max(0, duel.hp2 - dmg)
            else:
                duel.hp1 = max(0, duel.hp1 - dmg)
        else:
            duel.last_log = f"💨 {actor_name} целился в голову, но пуля просвистела мимо!"

    elif action == "heal":
        heal = random.randint(15, 22)
        if is_p1:
            duel.hp1 = min(100, duel.hp1 + heal)
            duel.shield1 = True
        else:
            duel.hp2 = min(100, duel.hp2 + heal)
            duel.shield2 = True
        duel.last_log = f"🛡 {actor_name} прыгнул в укрытие (броня на 1 удар) и восстановил +{heal} HP!"
    else:
        await callback.answer()
        return

    duel.updated_at = time.monotonic()

    # Проверка победы
    if duel.hp1 <= 0 or duel.hp2 <= 0:
        _DUELS.pop(did, None)
        if duel.hp2 <= 0:
            winner_id, loser_id, winner_name = duel.p1_id, duel.p2_id or 0, duel.p1_name
        else:
            winner_id, loser_id, winner_name = duel.p2_id or 0, duel.p1_id, duel.p2_name or ""
        footer = await _settle_duel_win(db, duel.chat_id, winner_id, loser_id, winner_name, duel.bet)
        await callback.message.edit_text(_render_duel_text(duel, finished_footer=footer))
        await callback.answer("🏆 Дуэль завершена!")
        return

    # Передача хода
    duel.turn_uid = (duel.p2_id or 0) if is_p1 else duel.p1_id
    try:
        await callback.message.edit_text(
            _render_duel_text(duel),
            reply_markup=_build_duel_keyboard(did),
        )
    except TelegramBadRequest:
        pass
    await callback.answer("Ход сделан!")


async def _settle_duel_win(
    db: Database, chat_id: int, winner_id: int, loser_id: int, winner_name: str, bet: int
) -> str:
    await db.add_xp(chat_id, winner_id, 3)
    w_link = user_mention(winner_id, winner_name)
    if bet > 0:
        ok = await db.transfer_balance(chat_id, loser_id, winner_id, bet)
        if ok:
            return (
                f"🏆 <b>Победитель дуэли: {w_link}!</b>\n"
                f"💰 Выигрыш: <b>+{format_coins(bet)}</b> и <b>+3 XP</b>!"
            )
        return f"🏆 <b>Победитель дуэли: {w_link}!</b> (+3 XP; ставка не переведена — недостаточно SV)."
    return f"🏆 <b>Победитель дуэли: {w_link}!</b> (<b>+3 XP</b>)"
