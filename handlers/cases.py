"""Кейсы CS 1.6 SchoolVips (250 SV) и Инвентарь скинов (!кейс, !кейсы, !инвентарь, !продать скин)."""

from __future__ import annotations

import asyncio
import random

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    CASE_PRICE,
    CASE_SKINS,
    CASE_SKINS_BY_ID,
    SKIN_RARITIES,
    roll_case_skin,
)
from utils.formatting import esc, format_coins, user_mention

router = Router(name="cases")

INV_PER_PAGE = 6


def _skin_label(skin_id: str) -> tuple[str, str, int]:
    sk = CASE_SKINS_BY_ID.get(skin_id)
    if not sk:
        return "⚪", skin_id, 50
    em = SKIN_RARITIES.get(sk.rarity, ("⚪", "Обычный", 1, 0.0))[0]
    return em, sk.name, sk.sell_price


async def _render_inventory_view(
    db: Database, chat_id: int, owner_id: int, owner_name: str, viewer_id: int, page: int = 0
) -> tuple[str, InlineKeyboardMarkup | None]:
    inv = await db.get_user_inventory(chat_id, owner_id)
    total = len(inv)
    is_self = viewer_id == owner_id

    if total == 0:
        kb = (
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text=f"📦 Открыть кейс ({format_coins(CASE_PRICE)})", callback_data=f"cs:open:{owner_id}")]
                ]
            )
            if is_self
            else None
        )
        return (
            f"🎒 <b>Инвентарь CS 1.6 — {esc(owner_name)}</b>\n\n"
            f"<i>Инвентарь пока пуст.</i>\n"
            f"Откройте кейс за <b>{format_coins(CASE_PRICE)}</b>: <code>!кейс</code>"
        ), kb

    total_value = sum(_skin_label(r["skin_id"])[2] for r in inv)
    total_pages = max(1, (total + INV_PER_PAGE - 1) // INV_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    chunk = inv[page * INV_PER_PAGE : (page + 1) * INV_PER_PAGE]

    lines = [
        f"🎒 <b>Инвентарь CS 1.6 — {esc(owner_name)}</b>\n",
        f"📦 Предметов: <b>{total}</b> • 💰 Общая стоимость: <b>{format_coins(total_value)}</b>\n",
    ]
    rows: list[list[InlineKeyboardButton]] = []
    start_num = page * INV_PER_PAGE + 1

    for idx, item in enumerate(chunk, start=start_num):
        em, name, price = _skin_label(item["skin_id"])
        lines.append(f"<b>{idx}.</b> {em} <b>{esc(name)}</b> — {format_coins(price)}")
        if is_self:
            short_name = name[:22] + ("…" if len(name) > 22 else "")
            rows.append([
                InlineKeyboardButton(
                    text=f"💰 Продать #{idx} {em} {short_name} (+{price} SV)",
                    callback_data=f"cs:sell:{owner_id}:{item['id']}:{page}",
                )
            ])

    if total_pages > 1:
        lines.append(f"\n<i>Страница {page + 1} из {total_pages}</i>")
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"cs:inv:{owner_id}:{page - 1}"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"cs:inv:{owner_id}:{page + 1}"))
        rows.append(nav)

    if is_self:
        has_common = any(
            (sk := CASE_SKINS_BY_ID.get(r["skin_id"])) is not None and sk.rarity == "common"
            for r in inv
        )
        ctrl: list[InlineKeyboardButton] = [
            InlineKeyboardButton(text=f"📦 Кейс ({CASE_PRICE} SV)", callback_data=f"cs:open:{owner_id}")
        ]
        if has_common:
            ctrl.append(
                InlineKeyboardButton(text="♻️ Продать ⚪ Обычные", callback_data=f"cs:sellc:{owner_id}")
            )
        rows.append(ctrl)

    return "\n".join(lines), (InlineKeyboardMarkup(inline_keyboard=rows) if rows else None)


async def _perform_case_open(
    target_msg: Message, db: Database, chat_id: int, user_id: int, user_name: str, edit_mode: bool = False
) -> None:
    """Атомарно открыть кейс за 250 SV с лёгкой анимацией прокрутки скинов."""
    skin = roll_case_skin()
    item_id, bal_after = await db.open_case_atomic(chat_id, user_id, CASE_PRICE, skin.skin_id)
    if item_id is None:
        text = (
            f"❌ Недостаточно SV-коинов! Кейс стоит <b>{format_coins(CASE_PRICE)}</b>, "
            f"ваш баланс: <b>{format_coins(bal_after)}</b>."
        )
        if edit_mode:
            await target_msg.edit_text(text, reply_markup=None)
        else:
            await target_msg.reply(text)
        return

    # 2 быстрых кадра прокрутки рулетки кейса
    decoys = random.sample(list(CASE_SKINS), k=2)
    d1_em = SKIN_RARITIES[decoys[0].rarity][0]
    d2_em = SKIN_RARITIES[decoys[1].rarity][0]

    msg_obj = target_msg
    if edit_mode:
        try:
            await target_msg.edit_text(f"📦 <b>Открываем кейс SchoolVips...</b>\n\n🎰 ➡️ {d1_em} {esc(decoys[0].name)}")
        except TelegramAPIError:
            pass
    else:
        msg_obj = await target_msg.reply(f"📦 <b>Открываем кейс SchoolVips...</b>\n\n🎰 ➡️ {d1_em} {esc(decoys[0].name)}")

    await asyncio.sleep(0.35)
    try:
        await msg_obj.edit_text(f"📦 <b>Открываем кейс SchoolVips...</b>\n\n🎰 ➡️ {d2_em} {esc(decoys[1].name)}")
    except TelegramAPIError:
        pass
    await asyncio.sleep(0.35)

    r_em, r_name, _, _ = SKIN_RARITIES[skin.rarity]
    jackpot_banner = "🔥🔥🔥 <b>НЕВЕРОЯТНЫЙ ДРОП! ТАЙНЫЙ НОЖ!</b> 🔥🔥🔥\n\n" if skin.rarity == "knife" else (
        "✨ <b>ЛЕГЕНДАРНЫЙ ДРОП!</b> ✨\n\n" if skin.rarity == "legendary" else ""
    )
    final_text = (
        f"{jackpot_banner}"
        f"📦 <b>Кейс SchoolVips открыт — {user_mention(user_id, user_name)}!</b>\n\n"
        f"🎉 Выпал скин: {r_em} <b>{esc(skin.name)}</b>\n"
        f"🏷 Редкость: <b>{r_em} {esc(r_name)}</b>\n"
        f"💰 Цена продажи: <b>{format_coins(skin.sell_price)}</b>\n"
        f"💳 Ваш баланс: <b>{format_coins(bal_after)}</b>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"💰 Продать (+{skin.sell_price} SV)",
                    callback_data=f"cs:sell1:{user_id}:{item_id}",
                ),
                InlineKeyboardButton(
                    text=f"📦 Ещё кейс ({CASE_PRICE} SV)",
                    callback_data=f"cs:open:{user_id}",
                ),
            ],
            [InlineKeyboardButton(text="🎒 Открыть инвентарь", callback_data=f"cs:inv:{user_id}:0")],
        ]
    )
    try:
        await msg_obj.edit_text(final_text, reply_markup=kb)
    except TelegramAPIError:
        pass


# ==============================================================================
# Команды: !кейсы, !кейс / !открыть кейс, !инвентарь, !продать скин
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("кейсы", "магазин кейсов"),
)
async def cmd_cases_showcase(message: Message, db: Database) -> None:
    """Показать информацию о кейсе SchoolVips (250 SV) и шансы выпадения."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    text = (
        f"📦 <b>Фирменный кейс CS 1.6 «SchoolVips»</b>\n\n"
        f"💰 Стоимость открытия: <b>{format_coins(CASE_PRICE)}</b>\n\n"
        f"<b>Шансы выпадения и цены продажи:</b>\n"
        f"• ⚪ Обычный — <b>56%</b> (55–95 SV)\n"
        f"• 🔵 Редкий — <b>26%</b> (150–220 SV)\n"
        f"• 🟣 Эпический — <b>12%</b> (350–480 SV)\n"
        f"• 🟠 Легендарный — <b>4.5%</b> (800–1 100 SV)\n"
        f"• 🔴 ★ Тайный нож — <b>1.5%</b> (2 200–3 200 SV!)\n\n"
        f"<i>Все выпавшие скины сохраняются в <code>!инвентарь</code>, а ваш самый редкий скин красуется в <code>!кто я</code>!</i>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"📦 Открыть кейс ({format_coins(CASE_PRICE)})", callback_data=f"cs:open:{message.from_user.id}")],
            [InlineKeyboardButton(text="🎒 Мой инвентарь", callback_data=f"cs:inv:{message.from_user.id}:0")],
        ]
    )
    await message.reply(text, reply_markup=kb)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("открыть кейс", "кейс", "case"),
)
async def cmd_open_case(message: Message, db: Database) -> None:
    """Мгновенно открыть кейс SchoolVips за 250 SV (!кейс)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return
    await _perform_case_open(
        message, db, message.chat.id, message.from_user.id, message.from_user.full_name, edit_mode=False
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("инвентарь", "мой инвентарь", "скины", "inv"),
)
async def cmd_inventory(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Открыть инвентарь скинов CS 1.6 (!инвентарь [@user])."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name
    text, kb = await _render_inventory_view(
        db, message.chat.id, uid, uname, viewer_id=message.from_user.id, page=0
    )
    await message.reply(text, reply_markup=kb)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("продать скин"),
)
async def cmd_sell_skin(message: Message, cmd_args: str, db: Database) -> None:
    """Продать скин по его номеру из !инвентарь (!продать скин <№>)."""
    if not message.from_user:
        return
    raw = cmd_args.strip().split()[0] if cmd_args.strip() else ""
    if not raw.isdigit() or int(raw) < 1:
        await message.reply("💰 Укажите номер скина из <code>!инвентарь</code>, например: <code>!продать скин 1</code>")
        return

    inv = await db.get_user_inventory(message.chat.id, message.from_user.id)
    pos = int(raw) - 1
    if pos >= len(inv):
        await message.reply(f"❌ У вас нет предмета под номером {raw} (всего в инвентаре: {len(inv)}).")
        return

    item_id = int(inv[pos]["id"])
    ok, skin_id, price, new_bal = await db.sell_inventory_item_atomic(
        message.chat.id, message.from_user.id, item_id
    )
    if not ok or not skin_id:
        await message.reply("❌ Этот предмет уже продан.")
        return
    em, name, _ = _skin_label(skin_id)
    await message.reply(
        f"💰 Продан скин {em} <b>{esc(name)}</b> за <b>+{format_coins(price)}</b>!\n"
        f"💳 Баланс: <b>{format_coins(new_bal)}</b>."
    )


@router.callback_query(F.data.startswith("cs:"))
async def cb_cases(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return
    action = parts[1]
    owner_id = int(parts[2])
    uid = callback.from_user.id
    chat_id = callback.message.chat.id

    if action == "inv" and len(parts) == 4:
        page = int(parts[3])
        m = await db.get_member_with_user(chat_id, owner_id)
        oname = m.get("full_name") or f"ID {owner_id}"
        text, kb = await _render_inventory_view(db, chat_id, owner_id, oname, viewer_id=uid, page=page)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer()
        return

    if uid != owner_id:
        await callback.answer("❌ Это чужой кейс / инвентарь! Откройте свой через !кейс или !инвентарь.", show_alert=True)
        return

    if action == "open":
        await callback.answer("📦 Крутим кейс...")
        await _perform_case_open(
            callback.message, db, chat_id, uid, callback.from_user.full_name, edit_mode=True
        )
        return

    if action == "sell1" and len(parts) == 4:
        item_id = int(parts[3])
        ok, skin_id, price, new_bal = await db.sell_inventory_item_atomic(chat_id, uid, item_id)
        if not ok or not skin_id:
            await callback.answer("❌ Этот скин уже продан!", show_alert=True)
            return
        em, name, _ = _skin_label(skin_id)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text=f"📦 Открыть ещё ({CASE_PRICE} SV)", callback_data=f"cs:open:{uid}"),
                    InlineKeyboardButton(text="🎒 Инвентарь", callback_data=f"cs:inv:{uid}:0"),
                ]
            ]
        )
        await callback.message.edit_text(
            f"💰 Скин {em} <b>{esc(name)}</b> продан за <b>+{format_coins(price)}</b>!\n"
            f"💳 Ваш баланс: <b>{format_coins(new_bal)}</b>.",
            reply_markup=kb,
        )
        await callback.answer(f"+{format_coins(price)}!")
        return

    if action == "sell" and len(parts) == 5:
        item_id = int(parts[3])
        page = int(parts[4])
        ok, skin_id, price, new_bal = await db.sell_inventory_item_atomic(chat_id, uid, item_id)
        if not ok or not skin_id:
            await callback.answer("❌ Предмет уже продан!", show_alert=True)
            return
        text, kb = await _render_inventory_view(db, chat_id, uid, callback.from_user.full_name, viewer_id=uid, page=page)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer(f"💰 Продано за +{format_coins(price)} (баланс: {format_coins(new_bal)})!")
        return

    if action == "sellc":
        cnt, total_sv, new_bal = await db.sell_inventory_by_rarities_atomic(chat_id, uid, {"common"})
        if cnt == 0:
            await callback.answer("ℹ️ Обычных скинов для продажи нет.", show_alert=True)
            return
        text, kb = await _render_inventory_view(db, chat_id, uid, callback.from_user.full_name, viewer_id=uid, page=0)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer(f"♻️ Продано {cnt} обычных скинов на +{format_coins(total_sv)}!", show_alert=True)
