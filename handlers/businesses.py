"""Виртуальные бизнесы (!бизнес, !бизнесы, !топ бизнесов) с прокачкой, налогом и защитой от дюпа."""

from __future__ import annotations

import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    BUSINESS_CATALOG,
    BUSINESS_COLLECT_COOLDOWN,
    BUSINESS_MAX_LEVEL,
    BUSINESS_MIN_MESSAGES_TODAY,
    BUSINESS_SELL_COOLDOWN,
    BusinessType,
    calc_business_net_income,
    calc_business_upgrade_cost,
)
from utils.formatting import esc, format_coins, format_duration_ru, user_mention

router = Router(name="businesses")

_BIZ_LIST: list[BusinessType] = list(BUSINESS_CATALOG.values())


def _find_business_type(query: str) -> BusinessType | None:
    q = query.strip().lower().replace("ё", "е")
    if not q:
        return None
    if q.isdigit() and 1 <= int(q) <= len(_BIZ_LIST):
        return _BIZ_LIST[int(q) - 1]
    for b in _BIZ_LIST:
        if q == b.biz_id or q in b.name.lower().replace("ё", "е"):
            return b
    return None


def _biz_display_title(biz: dict) -> tuple[str, str]:
    btype = BUSINESS_CATALOG.get(biz["biz_id"])
    em = btype.emoji if btype else "🏢"
    base_name = btype.name if btype else biz["biz_id"]
    title = biz["custom_name"] or base_name
    return em, title


async def _render_business_card(
    db: Database, chat_id: int, owner_id: int, owner_name: str, is_self: bool
) -> tuple[str, InlineKeyboardMarkup | None]:
    biz = await db.get_business(chat_id, owner_id)
    if not biz:
        return (
            f"🏢 У участника {user_mention(owner_id, owner_name)} пока нет своего бизнеса.\n"
            f"Открыть каталог бизнесов: <code>!бизнесы</code>"
        ), None

    btype = BUSINESS_CATALOG.get(biz["biz_id"])
    em, title = _biz_display_title(biz)
    lvl = int(biz["level"])
    base_price = btype.price if btype else 500
    base_income = btype.base_income if btype else 65
    gross, tax_pct, net = calc_business_net_income(base_income, lvl)

    now = int(time.time())
    last_col = int(biz["last_collect_at"])
    col_rem = max(0, BUSINESS_COLLECT_COOLDOWN - (now - last_col))
    col_line = (
        "✅ <b>Готов к сбору!</b>"
        if col_rem == 0
        else f"⏳ До сбора: <b>{format_duration_ru(col_rem, compact=True)}</b>"
    )

    mem = await db.ensure_member(chat_id, owner_id)
    msgs_today = int(mem.get("messages_today", 0))
    act_mark = "✅" if msgs_today >= BUSINESS_MIN_MESSAGES_TODAY else "⚠️"

    tax_line = f" (налог/аренда {tax_pct}%)" if tax_pct > 0 else " (без налога)"
    if lvl < BUSINESS_MAX_LEVEL:
        up_cost = calc_business_upgrade_cost(base_price, lvl)
        _, _, next_net = calc_business_net_income(base_income, lvl + 1)
        up_line = (
            f"⬆️ Улучшение до <b>{lvl + 1} ур.</b>: <b>{format_coins(up_cost)}</b> "
            f"(доход станет <b>{format_coins(next_net)}</b> / 12ч)"
        )
    else:
        up_cost = 0
        up_line = "🏆 Достигнут максимальный <b>10 уровень</b> бизнеса!"

    text = (
        f"{em} <b>Бизнес — {esc(title)}</b>\n"
        f"👤 Владелец: {user_mention(owner_id, owner_name)}\n"
        f"⭐ Уровень: <b>{lvl}/{BUSINESS_MAX_LEVEL}</b>\n"
        f"💵 Чистый доход (раз в 12ч): <b>+{format_coins(net)}</b>{tax_line}\n"
        f"📊 Всего заработано: <b>{format_coins(biz['total_earned'])}</b>\n"
        f"🕒 Статус прибыли: {col_line}\n"
        f"{act_mark} Активность сегодня: <b>{msgs_today}/{BUSINESS_MIN_MESSAGES_TODAY}</b> сообщ. <i>(нужно для сбора)</i>\n"
        f"{up_line}"
    )

    if not is_self:
        return text, None

    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=f"💵 Собрать прибыль (+{format_coins(net)})", callback_data=f"biz:col:{owner_id}")]
    ]
    if lvl < BUSINESS_MAX_LEVEL:
        rows.append([
            InlineKeyboardButton(
                text=f"⬆️ Прокачать до {lvl + 1} ур. ({format_coins(up_cost)})",
                callback_data=f"biz:up:{owner_id}",
            )
        ])
    sell_refund = base_price // 2
    rows.append([
        InlineKeyboardButton(text="🏆 Топ бизнесов", callback_data=f"biz:top:{chat_id}"),
        InlineKeyboardButton(text=f"🏷 Продать ({format_coins(sell_refund)})", callback_data=f"biz:sell1:{owner_id}"),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_top_businesses(db: Database, chat_id: int) -> str:
    top = await db.get_top_businesses(chat_id, limit=10)
    if not top:
        return (
            "🏆 <b>Топ бизнесов SchoolVips</b>\n\n"
            "<i>В беседе пока никто не открыл свой бизнес.</i>\n"
            "Открыть каталог: <code>!бизнесы</code>"
        )

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🏆 <b>Топ бизнесов беседы SchoolVips</b>\n"]
    for idx, b in enumerate(top, start=1):
        badge = medals.get(idx, f"<b>{idx}.</b>")
        em, title = _biz_display_title(b)
        btype = BUSINESS_CATALOG.get(b["biz_id"])
        base_inc = btype.base_income if btype else 0
        _, _, net = calc_business_net_income(base_inc, int(b["level"]))
        owner_name = esc(b["owner_name"] or f"ID {b['user_id']}")
        lines.append(
            f"{badge} {em} <b>{esc(title)}</b> (ур. {b['level']}) — <b>{format_coins(net)}</b>/12ч\n"
            f"     👤 Владелец: <b>{owner_name}</b>"
        )
    return "\n".join(lines)


# ==============================================================================
# Команды: !бизнесы, !купить бизнес, !бизнес, !топ бизнесов, !название бизнеса
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("топ бизнесов", "бизнесы топ", "рейтинг бизнесов"),
)
async def cmd_top_businesses(message: Message, db: Database) -> None:
    text = await _render_top_businesses(db, message.chat.id)
    await message.reply(text)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("бизнесы", "магазин бизнесов", "каталог бизнесов"),
)
async def cmd_business_catalog(message: Message, db: Database) -> None:
    """Открыть каталог виртуальных бизнесов (!бизнесы)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    lines = ["🏢 <b>Каталог бизнесов SchoolVips</b>\n"]
    rows: list[list[InlineKeyboardButton]] = []
    for idx, b in enumerate(_BIZ_LIST, start=1):
        _, tax_pct, net1 = calc_business_net_income(b.base_income, 1)
        _, _, net10 = calc_business_net_income(b.base_income, BUSINESS_MAX_LEVEL)
        tax_note = f" (налог {tax_pct}%)" if tax_pct > 0 else ""
        lines.append(
            f"<b>{idx}. {b.emoji} {esc(b.name)}</b> — <b>{format_coins(b.price)}</b>\n"
            f"   💵 Доход: <b>{format_coins(net1)}</b>/12ч{tax_note} → до <b>{format_coins(net10)}</b> на 10 ур.\n"
            f"   <i>{esc(b.description)}</i>"
        )
        rows.append([
            InlineKeyboardButton(
                text=f"🏢 Купить {b.emoji} {b.name} ({format_coins(b.price)})",
                callback_data=f"biz:buy:{message.from_user.id}:{b.biz_id}",
            )
        ])

    rows.append([InlineKeyboardButton(text="🏆 Топ бизнесов беседы", callback_data=f"biz:top:{message.chat.id}")])
    lines.append(
        "\n💡 <i>Купить можно 1 бизнес. Первый сбор доступен через 12 часов после покупки "
        "(требуется минимум 3 сообщения в беседе за день).</i>"
    )
    await message.reply("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("купить бизнес", "открыть бизнес"),
)
async def cmd_buy_business(message: Message, cmd_args: str, db: Database) -> None:
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    btype = _find_business_type(cmd_args)
    if not btype:
        await message.reply(
            "🏢 Укажите номер или название бизнеса! Посмотреть каталог: <code>!бизнесы</code>\n"
            "<b>Пример:</b> <code>!купить бизнес 1</code>"
        )
        return

    mem = await db.ensure_member(message.chat.id, message.from_user.id)
    last_sold = int(mem.get("last_business_sold_at", 0))
    now = int(time.time())
    if last_sold > 0 and (now - last_sold) < BUSINESS_SELL_COOLDOWN:
        rem = BUSINESS_SELL_COOLDOWN - (now - last_sold)
        await message.reply(
            f"⏳ После продажи прошлого бизнеса купить новый можно через <b>{format_duration_ru(rem)}</b>."
        )
        return

    biz, err = await db.buy_business_atomic(
        message.chat.id, message.from_user.id, btype.biz_id, btype.price, now_ts=now
    )
    if err == "already_has_business":
        await message.reply("❌ У вас уже есть бизнес! Откройте его через <code>!бизнес</code>.")
        return
    if err == "insufficient_funds":
        await message.reply(
            f"❌ Недостаточно SV-коинов! {btype.emoji} <b>{esc(btype.name)}</b> стоит "
            f"<b>{format_coins(btype.price)}</b>, ваш баланс: <b>{format_coins(mem['balance'])}</b>."
        )
        return

    text, kb = await _render_business_card(
        db, message.chat.id, message.from_user.id, message.from_user.full_name, is_self=True
    )
    await message.reply(
        f"🎉 Поздравляем с открытием бизнеса {btype.emoji} <b>{esc(btype.name)}</b>!\n\n{text}",
        reply_markup=kb,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("название бизнеса", "переименовать бизнес"),
)
async def cmd_rename_business(message: Message, cmd_args: str, db: Database) -> None:
    if not message.from_user:
        return
    new_name = cmd_args.strip().strip("\"'«»").strip()
    if not new_name or len(new_name) < 2 or len(new_name) > 36 or "\n" in new_name:
        await message.reply("📝 Укажите название от 2 до 36 символов: <code>!название бизнеса Буфет №1</code>")
        return
    ok = await db.rename_business(message.chat.id, message.from_user.id, new_name)
    if not ok:
        await message.reply("❌ У вас пока нет бизнеса. Каталог: <code>!бизнесы</code>")
        return
    await message.reply(f"✅ Новое название вашего бизнеса: <b>{esc(new_name)}</b>!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("бизнес", "мой бизнес"),
)
async def cmd_my_business(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Показать карточку своего (или чужого) бизнеса (!бизнес [@user])."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name
    text, kb = await _render_business_card(
        db, message.chat.id, uid, uname, is_self=(uid == message.from_user.id)
    )
    await message.reply(text, reply_markup=kb)


# ==============================================================================
# Интерактивные кнопки бизнеса (сбор, прокачка, покупка, продажа, топ)
# ==============================================================================
@router.callback_query(F.data.startswith("biz:"))
async def cb_business(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return
    action = parts[1]
    uid = callback.from_user.id
    chat_id = callback.message.chat.id

    if action == "top":
        target_chat_id = int(parts[2])
        text = await _render_top_businesses(db, target_chat_id)
        try:
            await callback.message.edit_text(text)
        except TelegramBadRequest:
            pass
        await callback.answer()
        return

    owner_id = int(parts[2])
    if uid != owner_id:
        await callback.answer("❌ Управлять этим бизнесом может только его владелец!", show_alert=True)
        return

    if action == "buy" and len(parts) == 4:
        btype = BUSINESS_CATALOG.get(parts[3])
        if not btype:
            await callback.answer("Бизнес не найден.", show_alert=True)
            return
        mem = await db.ensure_member(chat_id, uid)
        now = int(time.time())
        last_sold = int(mem.get("last_business_sold_at", 0))
        if last_sold > 0 and (now - last_sold) < BUSINESS_SELL_COOLDOWN:
            rem = BUSINESS_SELL_COOLDOWN - (now - last_sold)
            await callback.answer(
                f"⏳ После продажи прошлого бизнеса подождите {format_duration_ru(rem, compact=True)}.",
                show_alert=True,
            )
            return

        _, err = await db.buy_business_atomic(chat_id, uid, btype.biz_id, btype.price, now_ts=now)
        if err == "already_has_business":
            await callback.answer("❌ У вас уже есть бизнес! Откройте !бизнес.", show_alert=True)
            return
        if err == "insufficient_funds":
            await callback.answer(
                f"❌ Недостаточно SV! Нужно {format_coins(btype.price)}, у вас {format_coins(mem['balance'])}.",
                show_alert=True,
            )
            return

        text, kb = await _render_business_card(db, chat_id, uid, callback.from_user.full_name, is_self=True)
        await callback.message.edit_text(f"🎉 Открыт новый бизнес {btype.emoji} <b>{esc(btype.name)}</b>!\n\n{text}", reply_markup=kb)
        await callback.answer("🏢 Бизнес куплен!")
        return

    biz = await db.get_business(chat_id, uid)
    if not biz:
        await callback.answer("ℹ️ У вас больше нет бизнеса.", show_alert=True)
        return
    btype = BUSINESS_CATALOG.get(biz["biz_id"])
    base_price = btype.price if btype else 500
    base_income = btype.base_income if btype else 65

    if action == "view":
        text, kb = await _render_business_card(db, chat_id, uid, callback.from_user.full_name, is_self=True)
        await callback.message.edit_text(text, reply_markup=kb)
        await callback.answer()
        return

    if action == "col":
        now = int(time.time())
        last_col = int(biz["last_collect_at"])
        if (now - last_col) < BUSINESS_COLLECT_COOLDOWN:
            rem = BUSINESS_COLLECT_COOLDOWN - (now - last_col)
            await callback.answer(
                f"⏳ Прибыль ещё копится! Осталось {format_duration_ru(rem, compact=True)}.",
                show_alert=True,
            )
            return

        mem = await db.ensure_member(chat_id, uid)
        if int(mem.get("messages_today", 0)) < BUSINESS_MIN_MESSAGES_TODAY:
            await callback.answer(
                f"⚠️ Анти-твинк защита: напишите минимум {BUSINESS_MIN_MESSAGES_TODAY} сообщения в беседе сегодня, чтобы собрать прибыль!",
                show_alert=True,
            )
            return

        _, _, net = calc_business_net_income(base_income, int(biz["level"]))
        ok, new_bal = await db.collect_business_atomic(chat_id, uid, last_col, now, net)
        if not ok:
            await callback.answer("⏳ Прибыль уже была собрана!", show_alert=True)
            return
        await db.add_xp(chat_id, uid, 2)
        text, kb = await _render_business_card(db, chat_id, uid, callback.from_user.full_name, is_self=True)
        await callback.message.edit_text(
            f"💵 Собрана прибыль бизнеса: <b>+{format_coins(net)}</b> и <b>+2 XP</b> (баланс: {format_coins(new_bal)})!\n\n{text}",
            reply_markup=kb,
        )
        await callback.answer(f"💵 +{format_coins(net)}!")
        return

    if action == "up":
        lvl = int(biz["level"])
        if lvl >= BUSINESS_MAX_LEVEL:
            await callback.answer("🏆 Максимальный 10 уровень уже достигнут!", show_alert=True)
            return
        cost = calc_business_upgrade_cost(base_price, lvl)
        ok, err = await db.upgrade_business_atomic(chat_id, uid, lvl, cost)
        if not ok:
            if err == "insufficient_funds":
                mem = await db.ensure_member(chat_id, uid)
                await callback.answer(
                    f"❌ Недостаточно SV! Нужно {format_coins(cost)}, у вас {format_coins(mem['balance'])}.",
                    show_alert=True,
                )
            else:
                await callback.answer("⏳ Обновите карточку бизнеса.", show_alert=True)
            return
        text, kb = await _render_business_card(db, chat_id, uid, callback.from_user.full_name, is_self=True)
        await callback.message.edit_text(
            f"⬆️ Бизнес прокачан до <b>{lvl + 1} уровня</b>!\n\n{text}",
            reply_markup=kb,
        )
        await callback.answer(f"⬆️ Уровень {lvl + 1}!")
        return

    if action == "sell1":
        now = int(time.time())
        created_at = int(biz["created_at"])
        if (now - created_at) < BUSINESS_SELL_COOLDOWN:
            rem = BUSINESS_SELL_COOLDOWN - (now - created_at)
            await callback.answer(
                f"⏳ Продать бизнес можно не раньше чем через 24ч после покупки (осталось {format_duration_ru(rem, compact=True)}).",
                show_alert=True,
            )
            return
        refund = base_price // 2
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text=f"🏷 Да, продать за {format_coins(refund)}", callback_data=f"biz:sell2:{uid}"),
                    InlineKeyboardButton(text="❌ Отмена", callback_data=f"biz:view:{uid}"),
                ]
            ]
        )
        await callback.message.edit_text(
            f"⚠️ Точно продать бизнес?\n"
            f"Вы получите 50% базовой цены (<b>{format_coins(refund)}</b>), вложения в прокачку не возвращаются, "
            f"а купить новый бизнес можно будет через 24 часа.",
            reply_markup=kb,
        )
        await callback.answer()
        return

    if action == "sell2":
        now = int(time.time())
        if (now - int(biz["created_at"])) < BUSINESS_SELL_COOLDOWN:
            await callback.answer("⏳ Ещё не прошло 24 часа с момента покупки!", show_alert=True)
            return
        refund = base_price // 2
        ok, new_bal = await db.sell_business_atomic(chat_id, uid, refund, now_ts=now)
        if not ok:
            await callback.answer("❌ Бизнес уже продан.", show_alert=True)
            return
        await callback.message.edit_text(
            f"🏷 Бизнес продан за <b>+{format_coins(refund)}</b> (баланс: <b>{format_coins(new_bal)}</b>).\n"
            f"<i>Открыть новый бизнес можно будет через 24 часа.</i>",
            reply_markup=None,
        )
        await callback.answer("Бизнес продан!")
