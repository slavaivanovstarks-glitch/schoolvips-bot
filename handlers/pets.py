"""Система питомцев: покупка за валюту SV, кормление, прокачка уровня, прогулки и топ питомцев."""

from __future__ import annotations

import random
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    PET_CATALOG,
    PET_FEED_COOLDOWN,
    PET_FEED_COST,
    PET_WALK_COOLDOWN,
    PetSpecies,
    pet_upgrade_cost,
)
from utils.formatting import (
    esc,
    format_coins,
    format_duration_ru,
    progress_bar,
    user_mention,
)

router = Router(name="pets")

_CATALOG_LIST: list[PetSpecies] = list(PET_CATALOG.values())


def _get_species(species_id: str) -> PetSpecies:
    return PET_CATALOG.get(species_id, _CATALOG_LIST[0])


def _pet_xp_to_next(level: int) -> int:
    return 50 + level * 25


def _render_pet_card(
    pet: dict, owner_id: int, owner_name: str, is_owner: bool
) -> tuple[str, InlineKeyboardMarkup | None]:
    species = _get_species(pet["species_id"])
    lvl = int(pet["level"])
    pet_xp = int(pet["xp"])
    need_xp = _pet_xp_to_next(lvl)
    satiety = max(0, min(100, int(pet["satiety"])))
    upg_cost = pet_upgrade_cost(lvl, species.price)
    walk_est_min = species.base_income + lvl * 12
    walk_est_max = int(walk_est_min * 1.6)

    text = (
        f"{species.emoji} <b>Питомец участника {user_mention(owner_id, owner_name)}</b>\n\n"
        f"🏷 Кличка: <b>{esc(pet['nickname'])}</b>\n"
        f"🐾 Вид: <b>{esc(species.name)}</b> (<i>{esc(species.rarity)}</i>)\n"
        f"⭐ Уровень: <b>{lvl}</b>\n"
        f"✨ Опыт питомца: <code>[{progress_bar(pet_xp, need_xp, 8)}]</code> {pet_xp}/{need_xp}\n"
        f"🍖 Сытость: <code>[{progress_bar(satiety, 100, 8)}]</code> {satiety}%\n"
        f"💰 Доход с прогулки: <b>{walk_est_min}–{walk_est_max} SV</b>\n\n"
        f"<i>Переименовать: <code>!имя питомца &lt;новая кличка&gt;</code></i>"
    )

    if not is_owner:
        return text, None

    chat_id = int(pet["chat_id"])
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🍖 Покормить ({PET_FEED_COST} SV)",
                    callback_data=f"pet:feed:{chat_id}:{owner_id}",
                ),
                InlineKeyboardButton(
                    text="🚶 На прогулку",
                    callback_data=f"pet:walk:{chat_id}:{owner_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"⬆️ Прокачать ур. ({upg_cost} SV)",
                    callback_data=f"pet:upg:{chat_id}:{owner_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🏷 Продать питомца (50%)",
                    callback_data=f"pet:sell_ask:{chat_id}:{owner_id}",
                ),
            ],
        ]
    )
    return text, kb


def _render_pet_shop(chat_id: int, buyer_id: int, balance: int) -> tuple[str, InlineKeyboardMarkup]:
    lines = [
        "🐾 <b>Магазин питомцев SchoolVips</b>\n",
        f"💰 Ваш баланс: <b>{format_coins(balance)}</b>\n",
    ]
    rows: list[list[InlineKeyboardButton]] = []
    for idx, sp in enumerate(_CATALOG_LIST, start=1):
        lines.append(
            f"{idx}. {sp.emoji} <b>{esc(sp.name)}</b> [{esc(sp.rarity)}] — <b>{format_coins(sp.price)}</b>\n"
            f"   └ <i>{esc(sp.description)}</i> (базовый доход: {sp.base_income} SV)"
        )
        rows.append([
            InlineKeyboardButton(
                text=f"🛒 Купить {sp.emoji} {sp.name} ({sp.price} SV)",
                callback_data=f"pet:buy:{chat_id}:{buyer_id}:{sp.species_id}",
            )
        ])

    lines.append("\n📌 Купить также можно командой: <code>!купить питомца &lt;номер&gt;</code>")
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("питомцы", "магазин питомцев", "магазин"),
)
async def cmd_pet_shop(message: Message, db: Database) -> None:
    """Открыть магазин питомцев."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    member = await db.ensure_member(message.chat.id, message.from_user.id)
    text, kb = _render_pet_shop(message.chat.id, message.from_user.id, int(member["balance"]))
    await message.reply(text, reply_markup=kb)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("купить питомца"),
)
async def cmd_buy_pet(message: Message, cmd_args: str, db: Database) -> None:
    """!купить питомца <номер или название>."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        return

    q = cmd_args.strip().lower()
    if not q:
        await message.reply(
            "🐾 Укажите номер или название питомца! Посмотреть ассортимент: <code>!питомцы</code>"
        )
        return

    chosen: PetSpecies | None = None
    if q.isdigit():
        idx = int(q)
        if 1 <= idx <= len(_CATALOG_LIST):
            chosen = _CATALOG_LIST[idx - 1]
    else:
        for sp in _CATALOG_LIST:
            if q in sp.name.lower() or q == sp.species_id:
                chosen = sp
                break

    if not chosen:
        await message.reply("❌ Питомец не найден! Посмотрите каталог: <code>!питомцы</code>.")
        return

    existing = await db.get_pet(message.chat.id, message.from_user.id)
    if existing:
        await message.reply(
            f"❌ У вас уже есть питомец <b>{esc(existing['nickname'])}</b>!\n"
            "Сначала продайте его в карточке <code>!питомец</code>, чтобы завести нового."
        )
        return

    member = await db.ensure_member(message.chat.id, message.from_user.id)
    if int(member["balance"]) < chosen.price:
        await message.reply(
            f"❌ Недостаточно SV-коинов! Нужно <b>{format_coins(chosen.price)}</b>, "
            f"а у вас <b>{format_coins(member['balance'])}</b>."
        )
        return

    await db.add_balance(message.chat.id, message.from_user.id, -chosen.price)
    pet = await db.create_or_replace_pet(
        message.chat.id, message.from_user.id, chosen.species_id, chosen.name, level=1
    )
    text, kb = _render_pet_card(
        pet, message.from_user.id, message.from_user.full_name, is_owner=True
    )
    await message.reply(
        f"🎉 Поздравляем с покупкой {chosen.emoji} <b>{esc(chosen.name)}</b>!\n\n{text}",
        reply_markup=kb,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("имя питомца", "переименовать питомца"),
)
async def cmd_rename_pet(message: Message, cmd_args: str, db: Database) -> None:
    """Изменить кличку своего питомца."""
    if not message.from_user:
        return
    pet = await db.get_pet(message.chat.id, message.from_user.id)
    if not pet:
        await message.reply("🐾 У вас пока нет питомца! Купить его можно в <code>!питомцы</code>.")
        return

    new_name = cmd_args.strip()
    if not new_name or len(new_name) > 32:
        await message.reply("📝 Укажите новую кличку (от 1 до 32 символов): <code>!имя питомца Барсик</code>")
        return

    await db.update_pet(message.chat.id, message.from_user.id, nickname=new_name)
    await message.reply(f"✅ Теперь вашего питомца зовут <b>{esc(new_name)}</b>!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("топ питомцев"),
)
async def cmd_top_pets(message: Message, db: Database) -> None:
    """Рейтинг самых прокачанных питомцев беседы."""
    top = await db.get_top_pets(message.chat.id, limit=10)
    if not top:
        await message.reply("🐾 В этой беседе пока никто не завёл питомца. Станьте первым: <code>!питомцы</code>!")
        return

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🏆 <b>Топ питомцев SchoolVips</b>\n"]
    for idx, p in enumerate(top, start=1):
        sp = _get_species(p["species_id"])
        rank_badge = medals.get(idx, f"{idx}.")
        owner_link = user_mention(int(p["user_id"]), p["owner_name"])
        lines.append(
            f"{rank_badge} {sp.emoji} <b>{esc(p['nickname'])}</b> ({esc(sp.name)}) — "
            f"<b>ур. {p['level']}</b>\n"
            f"   └ Хозяин: {owner_link}"
        )
    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("питомец", "мой питомец"),
)
async def cmd_my_pet(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Посмотреть карточку своего питомца или питомца другого участника."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name
    is_owner = uid == message.from_user.id

    pet = await db.get_pet(message.chat.id, uid)
    if not pet:
        if is_owner:
            await message.reply(
                "🐾 У вас ещё нет питомца!\n"
                "Откройте магазин командой <code>!питомцы</code> и выберите верного друга."
            )
        else:
            await message.reply(f"🐾 У {user_mention(uid, uname)} пока нет питомца.")
        return

    text, kb = _render_pet_card(pet, uid, uname, is_owner=is_owner)
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("pet:"))
async def cb_pet_actions(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 4:
        return

    action = parts[1]
    chat_id = int(parts[2])
    owner_id = int(parts[3])

    if callback.from_user.id != owner_id:
        await callback.answer("❌ Управлять питомцем может только его хозяин!", show_alert=True)
        return

    if action == "buy" and len(parts) == 5:
        species_id = parts[4]
        chosen = PET_CATALOG.get(species_id)
        if not chosen:
            await callback.answer("❌ Питомец не найден.", show_alert=True)
            return
        if await db.get_pet(chat_id, owner_id):
            await callback.answer("❌ У вас уже есть питомец! Сначала продайте текущего в !питомец.", show_alert=True)
            return
        member = await db.ensure_member(chat_id, owner_id)
        if int(member["balance"]) < chosen.price:
            await callback.answer(
                f"❌ Недостаточно SV! Нужно {format_coins(chosen.price)}, у вас {format_coins(member['balance'])}.",
                show_alert=True,
            )
            return
        await db.add_balance(chat_id, owner_id, -chosen.price)
        pet = await db.create_or_replace_pet(chat_id, owner_id, chosen.species_id, chosen.name, level=1)
        text, kb = _render_pet_card(pet, owner_id, callback.from_user.full_name, is_owner=True)
        await callback.message.edit_text(
            f"🎉 Вы купили {chosen.emoji} <b>{esc(chosen.name)}</b>!\n\n{text}",
            reply_markup=kb,
        )
        await callback.answer("Питомец куплен! 🐾")
        return

    pet = await db.get_pet(chat_id, owner_id)
    if not pet:
        await callback.answer("🐾 У вас больше нет питомца.", show_alert=True)
        return

    species = _get_species(pet["species_id"])
    now = int(time.time())

    if action == "feed":
        last_fed = int(pet["last_fed_at"])
        if last_fed > 0 and (now - last_fed) < PET_FEED_COOLDOWN:
            rem = PET_FEED_COOLDOWN - (now - last_fed)
            await callback.answer(
                f"🍖 Питомец ещё сыт! Покормить можно через {format_duration_ru(rem, compact=True)}.",
                show_alert=True,
            )
            return
        member = await db.ensure_member(chat_id, owner_id)
        if int(member["balance"]) < PET_FEED_COST:
            await callback.answer(f"❌ Нужно {format_coins(PET_FEED_COST)} на корм!", show_alert=True)
            return

        await db.add_balance(chat_id, owner_id, -PET_FEED_COST)
        lvl = int(pet["level"])
        new_xp = int(pet["xp"]) + 15
        leveled = False
        while new_xp >= _pet_xp_to_next(lvl):
            new_xp -= _pet_xp_to_next(lvl)
            lvl += 1
            leveled = True

        await db.update_pet(
            chat_id, owner_id, satiety=100, xp=new_xp, level=lvl, last_fed_at=now
        )
        updated = await db.get_pet(chat_id, owner_id)
        text, kb = _render_pet_card(updated, owner_id, callback.from_user.full_name, is_owner=True)
        note = " 🎉 Уровень питомца вырос!" if leveled else ""
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer(f"🍖 Питомец сыт (+15 XP питомца)!{note}", show_alert=leveled)
        return

    if action == "upg":
        lvl = int(pet["level"])
        cost = pet_upgrade_cost(lvl, species.price)
        member = await db.ensure_member(chat_id, owner_id)
        if int(member["balance"]) < cost:
            await callback.answer(
                f"❌ Недостаточно средств! Для прокачки нужно {format_coins(cost)}.",
                show_alert=True,
            )
            return

        await db.add_balance(chat_id, owner_id, -cost)
        await db.update_pet(chat_id, owner_id, level=lvl + 1)
        updated = await db.get_pet(chat_id, owner_id)
        text, kb = _render_pet_card(updated, owner_id, callback.from_user.full_name, is_owner=True)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer(f"⬆️ Питомец прокачан до {lvl + 1} уровня!", show_alert=True)
        return

    if action == "walk":
        last_walk = int(pet["last_walk_at"])
        if last_walk > 0 and (now - last_walk) < PET_WALK_COOLDOWN:
            rem = PET_WALK_COOLDOWN - (now - last_walk)
            await callback.answer(
                f"🐾 Питомец отдыхает! На прогулку через {format_duration_ru(rem, compact=True)}.",
                show_alert=True,
            )
            return

        lvl = int(pet["level"])
        satiety = int(pet["satiety"])
        if satiety < 20:
            await callback.answer("🍖 Питомец слишком голоден для прогулки! Сначала покормите его.", show_alert=True)
            return

        min_loot = species.base_income + lvl * 12
        max_loot = int(min_loot * 1.6)
        found_coins = random.randint(min_loot, max_loot)
        owner_xp_gain = 2

        new_pet_xp = int(pet["xp"]) + 20
        new_lvl = lvl
        while new_pet_xp >= _pet_xp_to_next(new_lvl):
            new_pet_xp -= _pet_xp_to_next(new_lvl)
            new_lvl += 1

        new_satiety = max(0, satiety - 20)
        await db.add_balance(chat_id, owner_id, found_coins)
        await db.add_xp(chat_id, owner_id, owner_xp_gain)
        await db.update_pet(
            chat_id,
            owner_id,
            level=new_lvl,
            xp=new_pet_xp,
            satiety=new_satiety,
            last_walk_at=now,
        )
        updated = await db.get_pet(chat_id, owner_id)
        text, kb = _render_pet_card(updated, owner_id, callback.from_user.full_name, is_owner=True)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer(
            f"🚶 Прогулка удалась! Найдено +{format_coins(found_coins)} и +{owner_xp_gain} XP!",
            show_alert=True,
        )
        return

    if action == "sell_ask":
        refund = species.price // 2
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"✅ Да, продать за {refund} SV",
                        callback_data=f"pet:sell_yes:{chat_id}:{owner_id}",
                    ),
                    InlineKeyboardButton(
                        text="❌ Оставить",
                        callback_data=f"pet:sell_no:{chat_id}:{owner_id}",
                    ),
                ]
            ]
        )
        await callback.message.edit_text(
            f"⚠️ Продать питомца {species.emoji} <b>{esc(pet['nickname'])}</b> (ур. {pet['level']}) "
            f"за <b>{format_coins(refund)}</b>?",
            reply_markup=kb,
        )
        await callback.answer()
        return

    if action == "sell_no":
        text, kb = _render_pet_card(pet, owner_id, callback.from_user.full_name, is_owner=True)
        await callback.message.edit_text(text, reply_markup=kb)
        await callback.answer("Питомец остался с вами ❤️")
        return

    if action == "sell_yes":
        refund = species.price // 2
        await db.delete_pet(chat_id, owner_id)
        new_bal = await db.add_balance(chat_id, owner_id, refund)
        await callback.message.edit_text(
            f"🏷 Питомец {species.emoji} <b>{esc(pet['nickname'])}</b> продан за <b>{format_coins(refund)}</b>.\n"
            f"💰 Ваш баланс: <b>{format_coins(new_bal)}</b>."
        )
        await callback.answer("Питомец продан.")
