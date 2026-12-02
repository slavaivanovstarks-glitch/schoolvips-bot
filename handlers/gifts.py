"""Магазин подарков (!подарки, !подарить подарок, !мои подарки) с сохранением в профиле !кто я."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import GIFT_CATALOG, GiftItem
from utils.formatting import esc, format_coins, format_date, user_mention

router = Router(name="gifts")

_GIFT_LIST: list[GiftItem] = list(GIFT_CATALOG.values())


def _find_gift(query: str) -> GiftItem | None:
    q = query.strip().lower().replace("ё", "е")
    if not q:
        return None
    if q.isdigit() and 1 <= int(q) <= len(_GIFT_LIST):
        return _GIFT_LIST[int(q) - 1]
    for item in _GIFT_LIST:
        norm_name = item.name.lower().replace("ё", "е")
        if q == item.gift_id or q in norm_name:
            return item
    # Доп. синонимы (роза/розы, пиццу, кольцо, корону)
    if "роз" in q:
        return GIFT_CATALOG["roses"]
    if "пицц" in q:
        return GIFT_CATALOG["pizza"]
    if "кольц" in q or "бриллиант" in q:
        return GIFT_CATALOG["diamond_ring"]
    if "корон" in q:
        return GIFT_CATALOG["sv_crown"]
    return None


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("подарки", "магазин подарков", "каталог подарков"),
)
async def cmd_gifts_catalog(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Показать каталог подарков за SV (!подарки [@user или ответом])."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    valid_target = (
        target
        if target
        and target.user_id != message.from_user.id
        and target.user_id != bot.id
        and not (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.is_bot
        )
        else None
    )

    lines = ["🎁 <b>Магазин подарков SchoolVips</b>\n"]
    rows: list[list[InlineKeyboardButton]] = []
    for idx, item in enumerate(_GIFT_LIST, start=1):
        lines.append(
            f"<b>{idx}. {item.emoji} {esc(item.name)}</b> — <b>{format_coins(item.price)}</b>\n"
            f"   <i>{esc(item.description)}</i>"
        )
        if valid_target:
            rows.append([
                InlineKeyboardButton(
                    text=f"🎁 Подарить {item.emoji} {item.name} ({format_coins(item.price)})",
                    callback_data=f"gft:{message.from_user.id}:{valid_target.user_id}:{item.gift_id}",
                )
            ])

    if valid_target:
        lines.append(
            f"\n🎯 Выбран получатель: {user_mention(valid_target.user_id, valid_target.full_name)}\n"
            f"<i>Нажмите на кнопку ниже, чтобы сразу вручить подарок!</i>"
        )
    else:
        lines.append(
            "\n💡 <b>Как подарить:</b>\n"
            "• Ответьте на сообщение участника командой <code>!подарки</code> и нажмите кнопку\n"
            "• Или напишите: <code>!подарить подарок @user &lt;№ или название&gt;</code>\n"
            "<i>Все подаренные подарки навсегда сохраняются в профиле (<code>!кто я</code>) с именем дарителя!</i>"
        )

    await message.reply(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("подарить подарок", "купить подарок", "вручить подарок"),
)
async def cmd_buy_and_send_gift(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Купить и вручить подарок участнику (!подарить подарок [@user или ответ] <№|название>)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    gift = _find_gift(rest)
    if not target or not gift:
        catalog_hint = "\n".join(
            f"{i}. {g.emoji} <b>{esc(g.name)}</b> — {format_coins(g.price)}"
            for i, g in enumerate(_GIFT_LIST, 1)
        )
        await message.reply(
            "🎁 <b>Использование:</b> <code>!подарить подарок [@user или ответом] &lt;№ или название&gt;</code>\n"
            "<b>Пример:</b> <code>!подарить подарок @friend 1</code> или <code>!подарить подарок корона</code>\n\n"
            f"{catalog_hint}"
        )
        return

    if target.user_id == message.from_user.id:
        await message.reply("😄 Подарки можно дарить только другим участникам беседы!")
        return
    if target.user_id == bot.id or (
        message.reply_to_message
        and message.reply_to_message.from_user
        and message.reply_to_message.from_user.is_bot
    ):
        await message.reply("🤖 Боту подарки не нужны — порадуйте реального участника!")
        return

    ok, bal_after = await db.buy_gift_atomic(
        chat_id=message.chat.id,
        sender_id=message.from_user.id,
        sender_name=message.from_user.full_name,
        recipient_id=target.user_id,
        gift_id=gift.gift_id,
        price=gift.price,
    )
    if not ok:
        await message.reply(
            f"❌ Недостаточно SV-коинов! Подарок {gift.emoji} <b>{esc(gift.name)}</b> стоит "
            f"<b>{format_coins(gift.price)}</b>, ваш баланс: <b>{format_coins(bal_after)}</b>."
        )
        return

    await message.reply(
        f"🎉🎁 {user_mention(message.from_user.id, message.from_user.full_name)} подарил(а) "
        f"{user_mention(target.user_id, target.full_name)}:\n"
        f"<b>{gift.emoji} {esc(gift.name)}</b> (за {format_coins(gift.price)})!\n\n"
        f"<i>Подарок навсегда сохранён в профиле получателя (<code>!кто я</code>)!</i>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("мои подарки", "подарки профиля"),
)
async def cmd_my_gifts(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Показать все полученные подарки участника с дарителями (!мои подарки [@user])."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name

    gifts = await db.get_user_gifts(message.chat.id, uid, limit=30)
    total = await db.count_user_gifts(message.chat.id, uid)
    if not gifts:
        await message.reply(
            f"🎁 У участника <b>{esc(uname)}</b> пока нет подарков.\n"
            f"Подарить подарок: <code>!подарки</code> (ответом на сообщение)"
        )
        return

    lines = [f"🎁 <b>Подарки участника {esc(uname)} ({total}):</b>\n"]
    for idx, row in enumerate(gifts, start=1):
        item = GIFT_CATALOG.get(row["gift_id"])
        em = item.emoji if item else "🎁"
        gname = item.name if item else row["gift_id"]
        giver = esc(row.get("giver_name") or row.get("sender_name") or f"ID {row['sender_id']}")
        dt = format_date(int(row["created_at"]))
        lines.append(f"{idx}. {em} <b>{esc(gname)}</b> — от <b>{giver}</b> (<code>{dt}</code>)")
    if total > len(gifts):
        lines.append(f"\n<i>Показаны последние {len(gifts)} из {total} подарков.</i>")

    await message.reply("\n".join(lines))


@router.callback_query(F.data.startswith("gft:"))
async def cb_buy_gift(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        return
    sender_id = int(parts[1])
    recipient_id = int(parts[2])
    gift_id = parts[3]

    if callback.from_user.id != sender_id:
        await callback.answer("❌ Это меню подарков открыл другой участник!", show_alert=True)
        return

    gift = GIFT_CATALOG.get(gift_id)
    if not gift:
        await callback.answer("Подарок не найден.", show_alert=True)
        return

    chat_id = callback.message.chat.id
    ok, bal_after = await db.buy_gift_atomic(
        chat_id=chat_id,
        sender_id=sender_id,
        sender_name=callback.from_user.full_name,
        recipient_id=recipient_id,
        gift_id=gift.gift_id,
        price=gift.price,
    )
    if not ok:
        await callback.answer(
            f"❌ Недостаточно SV! Нужно {format_coins(gift.price)}, у вас {format_coins(bal_after)}.",
            show_alert=True,
        )
        return

    rec_m = await db.get_member_with_user(chat_id, recipient_id)
    rec_name = rec_m.get("full_name") or f"ID {recipient_id}"
    try:
        await callback.message.edit_text(
            f"🎉🎁 {user_mention(sender_id, callback.from_user.full_name)} подарил(а) "
            f"{user_mention(recipient_id, rec_name)}:\n"
            f"<b>{gift.emoji} {esc(gift.name)}</b> (за {format_coins(gift.price)})!\n\n"
            f"<i>Подарок сохранён в профиле получателя (<code>!кто я</code>)!</i>",
            reply_markup=None,
        )
    except TelegramBadRequest:
        pass
    await callback.answer(f"🎁 Подарок {gift.emoji} {gift.name} вручён!")
