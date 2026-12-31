"""Главная админ-панель владельца беседы (!панель / !админка / /admin) и быстрые команды владельца."""

from __future__ import annotations

import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import Config
from database.db import Database
from handlers.birthdays import format_birthday_date, parse_birthday_ddmm
from services.a2s import parse_server_address, query_cs16_server
from services.admin_log import send_moderation_log
from services.permissions import get_effective_rank, is_chat_owner
from services.scheduler import (
    DEFAULT_NEW_YEAR_PHOTO_PATH,
    restore_user_chat_permissions,
    send_new_year_greeting,
)
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    AUTOMOD_ACTION_LABELS,
    AUTOMOD_ACTIONS,
    BOT_DISPLAY_NAME,
    COURT_ROLES,
    CREATOR_RANK_LEVEL,
    DEFAULT_BLACKJACK_COOLDOWN,
    DEFAULT_CROCODILE_COOLDOWN,
    DEFAULT_MINES_COOLDOWN,
    DEFAULT_NEW_YEAR_TEXT,
    DEFAULT_RIOT_COOLDOWN,
    DEFAULT_RIOT_REWARD,
    DEFAULT_RUSSIAN_ROULETTE_COOLDOWN,
    MAFIA_ROLES,
    MEMBER_RANK_LEVEL,
    PERMISSION_KEYS,
    PERMISSION_LABELS,
    PET_CATALOG,
    PetSpecies,
    get_marriage_tier,
)
from utils.formatting import (
    MSK_TZ,
    calculate_level,
    esc,
    format_coins,
    format_duration_ru,
    user_mention,
    xp_for_level,
)
from utils.profanity import DEFAULT_RUSSIAN_PROFANITY_WORDS

router = Router(name="admin_panel")
_PET_LIST: list[PetSpecies] = list(PET_CATALOG.values())


class AdminInputStates(StatesGroup):
    find_user = State()
    set_user_xp = State()
    set_user_level = State()
    set_user_balance = State()
    set_marriage_days = State()
    create_rank = State()
    rename_rank = State()
    set_rank_emoji = State()
    set_user_birthday = State()
    set_welcome = State()
    set_rules = State()
    add_server = State()
    set_daily_xp = State()
    set_daily_coins = State()
    set_blackjack_cooldown = State()
    set_crocodile_cooldown = State()
    set_mines_cooldown = State()
    set_rr_cooldown = State()
    set_riot_cooldown = State()
    set_riot_reward = State()
    set_ad_whitelist = State()
    add_stopwords = State()
    remove_stopword = State()
    set_log_chat = State()
    add_log_recipient = State()
    set_ny_text = State()
    set_ny_photo = State()
    restore_db = State()


def _cancel_kb(chat_id: int, back_cb: str | None = None) -> InlineKeyboardMarkup:
    target = back_cb or f"adm:home:{chat_id}"
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=target)]]
    )


async def _verify_owner_cb(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config, chat_id: int
) -> bool:
    if not callback.from_user:
        return False
    if await is_chat_owner(bot, db, config, chat_id, callback.from_user.id):
        return True
    await callback.answer(
        "👑 Доступ запрещён! Главная админ-панель доступна только владельцу беседы.",
        show_alert=True,
    )
    return False


# ==============================================================================
# Генерация экранов Главной Админ-Панели
# ==============================================================================
async def _render_home(db: Database, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    chat = await db.ensure_chat(chat_id)
    stats = await db.get_chat_stats(chat_id)
    title = esc(chat["title"] or f"Чат {chat_id}")
    w_status = "✅ Вкл" if chat["welcome_enabled"] else "❌ Выкл"

    text = (
        f"👑 <b>Главная админ-панель — {esc(BOT_DISPLAY_NAME)}</b>\n"
        f"💬 Беседа: <b>{title}</b> (<code>{chat_id}</code>)\n\n"
        f"📊 <b>Сводка беседы:</b>\n"
        f"• 👥 Участников в базе: <b>{stats['members']}</b>\n"
        f"• 💬 Всего сообщений: <b>{stats['messages']}</b>\n"
        f"• 💍 Активных браков: <b>{stats['marriages']}</b>\n"
        f"• 🐾 Питомцев: <b>{stats['pets']}</b>\n"
        f"• 🖥 Серверов CS 1.6: <b>{stats['servers']}</b>\n"
        f"• 🔨 Банов / 🔇 Мутов: <b>{stats['active_bans']}</b> / <b>{stats['active_mutes']}</b>\n"
        f"• 👋 Автоприветствие: <b>{w_status}</b>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👤 Участники (Опыт / Баланс / Питомцы / Ранги)", callback_data=f"adm:users:{chat_id}:0")],
            [
                InlineKeyboardButton(text="🎖 Ранги и права", callback_data=f"adm:ranks:{chat_id}"),
                InlineKeyboardButton(text="🖥 Серверы CS 1.6", callback_data=f"adm:servers:{chat_id}"),
            ],
            [
                InlineKeyboardButton(text="👋 Приветствие / Правила", callback_data=f"adm:texts:{chat_id}"),
                InlineKeyboardButton(text="⚙️ Настройки бота", callback_data=f"adm:cfg:{chat_id}"),
            ],
            [
                InlineKeyboardButton(text="🎭 Мафия: роли", callback_data=f"adm:mafia:{chat_id}"),
                InlineKeyboardButton(text="⚖️ Суд: роли", callback_data=f"adm:court:{chat_id}"),
            ],
            [
                InlineKeyboardButton(text="🛡 Автомодерация", callback_data=f"adm:amod:{chat_id}"),
                InlineKeyboardButton(text="📋 Логи админов", callback_data=f"adm:logs:{chat_id}"),
            ],
            [
                InlineKeyboardButton(text="🎄 Новый год (Поздравление 00:00 МСК)", callback_data=f"adm:ny:{chat_id}"),
            ],
            [
                InlineKeyboardButton(text="💾 Бэкап БД", callback_data=f"adm:backup:{chat_id}"),
                InlineKeyboardButton(text="📥 Восстановить БД", callback_data=f"adm:restore:{chat_id}"),
            ],
            [
                InlineKeyboardButton(text="✖️ Закрыть", callback_data=f"adm:close:{chat_id}"),
            ],
        ]
    )
    return text, kb


async def _render_users_list(
    db: Database, chat_id: int, page: int = 0
) -> tuple[str, InlineKeyboardMarkup]:
    per_page = 8
    members = await db.list_recent_members(chat_id, limit=per_page + 1, offset=page * per_page)
    has_next = len(members) > per_page
    members = members[:per_page]

    lines = [
        "👤 <b>Управление участниками</b>\n",
        "Выберите участника из списка ниже или найдите его по <code>@username</code> / <code>ID</code>:\n",
    ]
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="🔍 Найти по @username или ID", callback_data=f"adm:ufind:{chat_id}")]
    ]
    for m in members:
        uid = int(m["user_id"])
        name = (m["full_name"] or f"ID {uid}")[:24]
        lvl = calculate_level(int(m["xp"]))[0]
        rows.append([
            InlineKeyboardButton(
                text=f"👤 {name} | Ур.{lvl} | {m['balance']} SV",
                callback_data=f"adm:user:{chat_id}:{uid}",
            )
        ])

    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"adm:users:{chat_id}:{page - 1}"))
    if has_next:
        nav.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"adm:users:{chat_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_user_card(
    bot: Bot, db: Database, config: Config, chat_id: int, uid: int
) -> tuple[str, InlineKeyboardMarkup]:
    m = await db.get_member_with_user(chat_id, uid)
    rank = await get_effective_rank(bot, db, config, chat_id, uid)
    pet = await db.get_pet(chat_id, uid)
    marriage = await db.get_marriage(chat_id, uid)
    chat = await db.ensure_chat(chat_id)

    name = m["full_name"] or f"ID {uid}"
    lvl, cur_xp, need_xp = calculate_level(int(m["xp"]))

    if pet:
        sp = PET_CATALOG.get(pet["species_id"])
        pet_str = f"{sp.emoji if sp else '🐾'} {esc(pet['nickname'])} (ур. {pet['level']})"
    else:
        pet_str = "Нет"

    if marriage:
        dur = max(0, int(time.time()) - int(marriage["married_at"]))
        tier = get_marriage_tier(dur)
        spouse_id = int(marriage["user2_id"]) if int(marriage["user1_id"]) == uid else int(marriage["user1_id"])
        spouse_name = marriage["user2_name"] if int(marriage["user1_id"]) == uid else marriage["user1_name"]
        mar_str = f"{tier.emoji} {esc(tier.title)} с {user_mention(spouse_id, spouse_name)} ({format_duration_ru(dur, compact=True)})"
    else:
        mar_str = "Нет"

    presets = await db.get_mafia_preset_roles(chat_id)
    pre_key = presets.get(uid)
    pre_role_str = (
        f"{MAFIA_ROLES[pre_key].emoji} {esc(MAFIA_ROLES[pre_key].name)}"
        if pre_key and pre_key in MAFIA_ROLES
        else "Случайно"
    )

    c_presets = await db.get_court_preset_roles(chat_id)
    c_key = c_presets.get(uid)
    c_role_str = (
        f"{COURT_ROLES[c_key].emoji} {esc(COURT_ROLES[c_key].name)}"
        if c_key and c_key in COURT_ROLES
        else "Случайно"
    )

    bday_str = (
        format_birthday_date(int(m["birth_day"]), int(m["birth_month"]))
        if m.get("birth_day") is not None and m.get("birth_month") is not None
        else "Не указан"
    )
    cnf_banned = int(m.get("confession_banned") or 0) == 1
    cnf_str = "❌ Отключены" if cnf_banned else "✅ Разрешены"
    am_exempt = int(m.get("automod_exempt") or 0) == 1
    am_ex_str = "✅ Есть (не проверяется)" if am_exempt else "❌ Нет (по рангу)"

    text = (
        f"👤 <b>Карточка участника (Админ-панель)</b>\n\n"
        f"🪪 Имя: {user_mention(uid, name)} (<code>{uid}</code>)\n"
        f"🎖 Ранг: {esc(rank['emoji'])} <b>{esc(rank['name'])}</b> [{rank['level']}]\n"
        f"⭐ Уровень: <b>{lvl}</b> • Опыт: <b>{m['xp']} XP</b> ({cur_xp}/{need_xp})\n"
        f"💰 Баланс: <b>{format_coins(m['balance'])}</b>\n"
        f"🎂 День рождения: <b>{esc(bday_str)}</b>\n"
        f"💌 Анонимные признания: <b>{cnf_str}</b>\n"
        f"🛡 Иммунитет от анти-мата/рекламы: <b>{am_ex_str}</b>\n"
        f"🐾 Питомец: <b>{pet_str}</b>\n"
        f"💍 Брак: {mar_str}\n"
        f"🎭 Роль в след. Мафии: <b>{pre_role_str}</b>\n"
        f"⚖️ Роль в след. Суде: <b>{c_role_str}</b>\n"
        f"❤️ Репутация: <b>{m['reputation']}</b> • ⚠️ Преды: <b>{m['warns_count']}/{chat['max_warns']}</b>"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✨ Опыт / Уровень", callback_data=f"adm:uxp:{chat_id}:{uid}"),
                InlineKeyboardButton(text="💰 Баланс SV", callback_data=f"adm:ubal:{chat_id}:{uid}"),
            ],
            [
                InlineKeyboardButton(text="🐾 Питомец", callback_data=f"adm:upet:{chat_id}:{uid}"),
                InlineKeyboardButton(text="🎖 Ранг", callback_data=f"adm:urank:{chat_id}:{uid}"),
            ],
            [
                InlineKeyboardButton(text="💍 Брак", callback_data=f"adm:umar:{chat_id}:{uid}"),
                InlineKeyboardButton(text="🛡 Модерация", callback_data=f"adm:umod:{chat_id}:{uid}"),
            ],
            [
                InlineKeyboardButton(text="🎂 День рождения", callback_data=f"adm:ubd:{chat_id}:{uid}"),
                InlineKeyboardButton(
                    text=("💌 Признания: ❌ Выкл" if cnf_banned else "💌 Признания: ✅ Вкл"),
                    callback_data=f"adm:ucnf:{chat_id}:{uid}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=("🛡 Иммун. анти-мата: ✅ Да" if am_exempt else "🛡 Иммун. анти-мата: ❌ Нет"),
                    callback_data=f"adm:uamex:{chat_id}:{uid}",
                ),
            ],
            [
                InlineKeyboardButton(text="🎭 Роль в Мафии", callback_data=f"adm:umaf:{chat_id}:{uid}"),
                InlineKeyboardButton(text="⚖️ Роль в Суде", callback_data=f"adm:ucrt:{chat_id}:{uid}"),
            ],
            [
                InlineKeyboardButton(text="⬅️ К участникам", callback_data=f"adm:users:{chat_id}:0"),
                InlineKeyboardButton(text="🏠 Главная", callback_data=f"adm:home:{chat_id}"),
            ],
        ]
    )
    return text, kb


# ==============================================================================
# Команды входа в Админ-Панель (!панель / !админка / /admin)
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("панель", "админка", "админпанель", "админ панель", "admin"),
)
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    Command("admin", "panel"),
)
async def cmd_open_admin_panel_group(
    message: Message, bot: Bot, db: Database, config: Config, state: FSMContext
) -> None:
    """Открыть Главную Админ-Панель в беседе (только владелец беседы)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply(
            "👑 <b>Главная админ-панель доступна исключительно владельцу беседы!</b>"
        )
        return

    await state.clear()
    text, kb = await _render_home(db, message.chat.id)
    await message.reply(text, reply_markup=kb)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    PrefixCommand("панель", "админка", "admin"),
)
@router.message(F.chat.type == ChatType.PRIVATE, Command("admin", "panel"))
async def cmd_open_admin_panel_dm(
    message: Message, db: Database, config: Config, state: FSMContext
) -> None:
    """Открыть Главную Админ-Панель в ЛС бота с выбором управляемой беседы."""
    if not message.from_user:
        return
    await state.clear()
    chats = await db.get_owner_chats(message.from_user.id, config.owner_ids)
    if not chats:
        rows_empty = []
        if message.from_user.id in config.owner_ids:
            rows_empty.append([
                InlineKeyboardButton(
                    text="📥 Восстановить БД из бэкапа (.db)",
                    callback_data="adm:restore:0",
                )
            ])
        await message.reply(
            "👑 У вас пока нет привязанных бесед, где вы являетесь владельцем.\n\n"
            "Добавьте бота в беседу проекта <b>SchoolVips</b>, выдайте ему права администратора "
            "и напишите там любое сообщение (или <code>!панель</code>).\n\n"
            "<i>Если вы только что обновили бота на хостинге и хотите вернуть прежнюю базу — "
            "нажмите кнопку ниже и отправьте файл бэкапа.</i>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows_empty) if rows_empty else None,
        )
        return

    if len(chats) == 1:
        text, kb = await _render_home(db, int(chats[0]["chat_id"]))
        await message.reply(text, reply_markup=kb)
        return

    rows = [
        [
            InlineKeyboardButton(
                text=f"💬 {c['title'] or c['chat_id']}",
                callback_data=f"adm:home:{c['chat_id']}",
            )
        ]
        for c in chats
    ]
    await message.reply(
        "👑 <b>Выберите беседу для управления:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(StateFilter(AdminInputStates), PrefixCommand("отмена"))
@router.message(StateFilter(AdminInputStates), Command("cancel"))
async def cmd_cancel_fsm(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.reply("✅ Текущий ввод в админ-панели отменён.")


# ==============================================================================
# Быстрые текстовые команды владельца прямо в беседе
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("выдать опыт", "забрать опыт", "установить опыт", "установить уровень"),
)
async def cmd_owner_xp_quick(
    message: Message, cmd_args: str, cmd_matched: str, bot: Bot, db: Database, config: Config
) -> None:
    """Быстрое управление опытом/уровнем участников (только владелец)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Управлять опытом и уровнем участников может только владелец беседы.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    val_token = rest.strip().split()[0] if rest.strip() else ""
    if not target or not val_token.isdigit():
        await message.reply(
            f"📝 <b>Использование:</b> <code>!{esc(cmd_matched)} [@user или ответ] &lt;число&gt;</code>"
        )
        return

    amount = int(val_token)
    if cmd_matched == "выдать опыт":
        new_xp, new_lvl, _ = await db.add_xp(message.chat.id, target.user_id, amount)
        action_str = f"выдано <b>+{amount} XP</b>"
    elif cmd_matched == "забрать опыт":
        new_xp, new_lvl, _ = await db.add_xp(message.chat.id, target.user_id, -amount)
        action_str = f"списано <b>-{amount} XP</b>"
    elif cmd_matched == "установить уровень":
        target_xp = xp_for_level(max(1, amount))
        new_xp, new_lvl = await db.set_xp(message.chat.id, target.user_id, target_xp)
        action_str = f"установлен <b>{new_lvl} уровень</b>"
    else:
        new_xp, new_lvl = await db.set_xp(message.chat.id, target.user_id, amount)
        action_str = f"установлено <b>{new_xp} XP</b>"

    await message.reply(
        f"👑 Участнику {user_mention(target.user_id, target.full_name)} {action_str}!\n"
        f"📊 Текущее состояние: <b>{new_xp} XP</b> (уровень <b>{new_lvl}</b>)."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("выдать баланс", "забрать баланс", "установить баланс"),
)
async def cmd_owner_balance_quick(
    message: Message, cmd_args: str, cmd_matched: str, bot: Bot, db: Database, config: Config
) -> None:
    """Быстрое управление балансом SV-коинов (только владелец)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Управлять игровым балансом может только владелец беседы.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    val_token = rest.strip().split()[0] if rest.strip() else ""
    if not target or not val_token.isdigit():
        await message.reply(
            f"📝 <b>Использование:</b> <code>!{esc(cmd_matched)} [@user или ответ] &lt;сумма&gt;</code>"
        )
        return

    amount = int(val_token)
    if cmd_matched == "выдать баланс":
        new_bal = await db.add_balance(message.chat.id, target.user_id, amount)
        verb = f"выдано <b>+{format_coins(amount)}</b>"
    elif cmd_matched == "забрать баланс":
        new_bal = await db.add_balance(message.chat.id, target.user_id, -amount)
        verb = f"списано <b>-{format_coins(amount)}</b>"
    else:
        new_bal = await db.set_balance(message.chat.id, target.user_id, amount)
        verb = f"установлен баланс <b>{format_coins(new_bal)}</b>"

    await message.reply(
        f"👑 Участнику {user_mention(target.user_id, target.full_name)} {verb}!\n"
        f"💰 Текущий баланс: <b>{format_coins(new_bal)}</b>."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("выдать питомца"),
)
async def cmd_owner_give_pet_quick(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Выдать любого питомца участнику (только владелец)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Выдавать питомцев может только владелец беседы.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    q = rest.strip().lower()
    if not target or not q:
        catalog_hint = "\n".join(f"{i}. {sp.emoji} {sp.name}" for i, sp in enumerate(_PET_LIST, 1))
        await message.reply(
            f"📝 <b>Использование:</b> <code>!выдать питомца [@user или ответ] &lt;номер/название&gt;</code>\n\n{catalog_hint}"
        )
        return

    chosen: PetSpecies | None = None
    if q.isdigit() and 1 <= int(q) <= len(_PET_LIST):
        chosen = _PET_LIST[int(q) - 1]
    else:
        for sp in _PET_LIST:
            if q in sp.name.lower() or q == sp.species_id:
                chosen = sp
                break

    if not chosen:
        await message.reply("❌ Питомец с таким номером/названием не найден.")
        return

    await db.create_or_replace_pet(
        message.chat.id, target.user_id, chosen.species_id, chosen.name, level=1
    )
    await message.reply(
        f"👑 Участнику {user_mention(target.user_id, target.full_name)} выдан питомец "
        f"{chosen.emoji} <b>{esc(chosen.name)}</b> (1 ур.)!"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("забрать питомца"),
)
async def cmd_owner_take_pet_quick(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Забрать питомца у участника (только владелец)."""
    if not message.from_user:
        return
    if not await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id):
        await message.reply("❌ Забирать питомцев может только владелец беседы.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Ответьте на сообщение участника или укажите <code>@username</code>.")
        return

    removed = await db.delete_pet(message.chat.id, target.user_id)
    if not removed:
        await message.reply(f"ℹ️ У {user_mention(target.user_id, target.full_name)} нет питомца.")
        return

    await message.reply(
        f"👑 У участника {user_mention(target.user_id, target.full_name)} изъят питомец."
    )


# ==============================================================================
# Интерактивные обработчики callback Главной Админ-Панели
# ==============================================================================
@router.callback_query(F.data.startswith("adm:"))
async def cb_admin_panel(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config, state: FSMContext
) -> None:
    if not callback.data or not callback.message or not callback.from_user:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return

    section = parts[1]
    chat_id = int(parts[2])

    if not await _verify_owner_cb(callback, bot, db, config, chat_id):
        return

    # Сброс FSM при переходах по меню
    if section not in ("ufind",):
        await state.clear()

    # ----- Главная и закрытие -----
    if section == "close":
        try:
            await callback.message.delete()
        except TelegramBadRequest:
            await callback.message.edit_text("👑 Админ-панель закрыта.")
        await callback.answer()
        return

    if section == "home":
        text, kb = await _render_home(db, chat_id)
        await _safe_edit(callback, text, kb)
        return

    # ----- Список и поиск участников -----
    if section == "users":
        page = int(parts[3]) if len(parts) > 3 else 0
        text, kb = await _render_users_list(db, chat_id, page)
        await _safe_edit(callback, text, kb)
        return

    if section == "ufind":
        await state.set_state(AdminInputStates.find_user)
        await state.update_data(adm_chat_id=chat_id)
        await _safe_edit(
            callback,
            "🔍 <b>Поиск участника</b>\n\nОтправьте <code>@username</code> или числовой <code>Telegram ID</code> участника:",
            _cancel_kb(chat_id, f"adm:users:{chat_id}:0"),
        )
        return

    if section == "user" and len(parts) >= 4:
        uid = int(parts[3])
        text, kb = await _render_user_card(bot, db, config, chat_id, uid)
        await _safe_edit(callback, text, kb)
        return

    # ----- Опыт и уровень участника -----
    if section == "uxp" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            op = parts[4]
            if op == "setxp":
                await state.set_state(AdminInputStates.set_user_xp)
                await state.update_data(adm_chat_id=chat_id, target_uid=uid)
                await _safe_edit(
                    callback,
                    f"✨ Введите новое точное количество <b>опыта (XP)</b> для пользователя <code>{uid}</code> (целое число ≥ 0):",
                    _cancel_kb(chat_id, f"adm:uxp:{chat_id}:{uid}"),
                )
                return
            if op == "setlvl":
                await state.set_state(AdminInputStates.set_user_level)
                await state.update_data(adm_chat_id=chat_id, target_uid=uid)
                await _safe_edit(
                    callback,
                    f"⭐ Введите новый <b>уровень</b> для пользователя <code>{uid}</code> (целое число ≥ 1):",
                    _cancel_kb(chat_id, f"adm:uxp:{chat_id}:{uid}"),
                )
                return
            delta = int(op)
            await db.add_xp(chat_id, uid, delta)
            await callback.answer(f"Опыт изменён ({delta:+d} XP) ✅")

        m = await db.get_member_with_user(chat_id, uid)
        lvl, cur, need = calculate_level(int(m["xp"]))
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="+5 XP", callback_data=f"adm:uxp:{chat_id}:{uid}:5"),
                    InlineKeyboardButton(text="+25 XP", callback_data=f"adm:uxp:{chat_id}:{uid}:25"),
                    InlineKeyboardButton(text="+100 XP", callback_data=f"adm:uxp:{chat_id}:{uid}:100"),
                ],
                [
                    InlineKeyboardButton(text="-5 XP", callback_data=f"adm:uxp:{chat_id}:{uid}:-5"),
                    InlineKeyboardButton(text="-25 XP", callback_data=f"adm:uxp:{chat_id}:{uid}:-25"),
                    InlineKeyboardButton(text="-100 XP", callback_data=f"adm:uxp:{chat_id}:{uid}:-100"),
                ],
                [
                    InlineKeyboardButton(text="✏️ Задать XP", callback_data=f"adm:uxp:{chat_id}:{uid}:setxp"),
                    InlineKeyboardButton(text="⭐ Задать уровень", callback_data=f"adm:uxp:{chat_id}:{uid}:setlvl"),
                ],
                [InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")],
            ]
        )
        await _safe_edit(
            callback,
            f"✨ <b>Опыт и уровень — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"⭐ Уровень: <b>{lvl}</b>\n"
            f"✨ Опыт: <b>{m['xp']} XP</b> ({cur}/{need})",
            kb,
        )
        return

    # ----- Игровой баланс участника -----
    if section == "ubal" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            op = parts[4]
            if op == "set":
                await state.set_state(AdminInputStates.set_user_balance)
                await state.update_data(adm_chat_id=chat_id, target_uid=uid)
                await _safe_edit(
                    callback,
                    f"💰 Введите новый точный баланс <b>SV-коинов</b> для <code>{uid}</code> (целое число ≥ 0):",
                    _cancel_kb(chat_id, f"adm:ubal:{chat_id}:{uid}"),
                )
                return
            delta = int(op)
            await db.add_balance(chat_id, uid, delta)
            await callback.answer(f"Баланс изменён ({delta:+d} SV) ✅")

        m = await db.get_member_with_user(chat_id, uid)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="+100 SV", callback_data=f"adm:ubal:{chat_id}:{uid}:100"),
                    InlineKeyboardButton(text="+500 SV", callback_data=f"adm:ubal:{chat_id}:{uid}:500"),
                    InlineKeyboardButton(text="+2500 SV", callback_data=f"adm:ubal:{chat_id}:{uid}:2500"),
                ],
                [
                    InlineKeyboardButton(text="-100 SV", callback_data=f"adm:ubal:{chat_id}:{uid}:-100"),
                    InlineKeyboardButton(text="-500 SV", callback_data=f"adm:ubal:{chat_id}:{uid}:-500"),
                    InlineKeyboardButton(text="-2500 SV", callback_data=f"adm:ubal:{chat_id}:{uid}:-2500"),
                ],
                [InlineKeyboardButton(text="✏️ Задать точный баланс", callback_data=f"adm:ubal:{chat_id}:{uid}:set")],
                [InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")],
            ]
        )
        await _safe_edit(
            callback,
            f"💰 <b>Баланс — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"Текущий баланс: <b>{format_coins(m['balance'])}</b>",
            kb,
        )
        return

    # ----- Питомец участника (выдать / прокачать / забрать) -----
    if section == "upet" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) >= 5:
            op = parts[4]
            if op == "give" and len(parts) == 6:
                sp_id = parts[5]
                sp = PET_CATALOG.get(sp_id)
                if sp:
                    await db.create_or_replace_pet(chat_id, uid, sp.species_id, sp.name, level=1)
                    await callback.answer(f"Выдан питомец {sp.emoji} {sp.name} ✅")
            elif op == "del":
                await db.delete_pet(chat_id, uid)
                await callback.answer("Питомец изъят 🗑")
            elif op in ("lvlup", "lvldn"):
                pet = await db.get_pet(chat_id, uid)
                if pet:
                    new_lvl = max(1, int(pet["level"]) + (1 if op == "lvlup" else -1))
                    await db.update_pet(chat_id, uid, level=new_lvl)
                    await callback.answer(f"Уровень питомца: {new_lvl} ✅")

        m = await db.get_member_with_user(chat_id, uid)
        pet = await db.get_pet(chat_id, uid)
        rows: list[list[InlineKeyboardButton]] = []
        if pet:
            sp = PET_CATALOG.get(pet["species_id"])
            pet_info = f"{sp.emoji if sp else '🐾'} <b>{esc(pet['nickname'])}</b> (ур. <b>{pet['level']}</b>)"
            rows.append([
                InlineKeyboardButton(text="⬆️ +1 ур.", callback_data=f"adm:upet:{chat_id}:{uid}:lvlup"),
                InlineKeyboardButton(text="⬇️ -1 ур.", callback_data=f"adm:upet:{chat_id}:{uid}:lvldn"),
                InlineKeyboardButton(text="🗑 Забрать", callback_data=f"adm:upet:{chat_id}:{uid}:del"),
            ])
        else:
            pet_info = "<i>Нет питомца</i>"

        # Кнопки выдачи любого питомца из каталога
        pair: list[InlineKeyboardButton] = []
        for sp in _PET_LIST:
            pair.append(
                InlineKeyboardButton(
                    text=f"➕ {sp.emoji} {sp.name}",
                    callback_data=f"adm:upet:{chat_id}:{uid}:give:{sp.species_id}",
                )
            )
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        rows.append([InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")])

        await _safe_edit(
            callback,
            f"🐾 <b>Управление питомцем — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"Текущий питомец: {pet_info}\n\n"
            f"Выберите действие или питомца для выдачи:",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Ранг участника -----
    if section == "urank" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            new_lvl = int(parts[4])
            if new_lvl >= CREATOR_RANK_LEVEL:
                await callback.answer("👑 Ранг Создателя нельзя передать!", show_alert=True)
                return
            if await is_chat_owner(bot, db, config, chat_id, uid):
                await callback.answer("👑 Владелец всегда сохраняет ранг Создателя!", show_alert=True)
                return
            await db.set_member_fields(chat_id, uid, rank_level=new_lvl)
            await callback.answer(f"Назначен ранг уровня {new_lvl} ✅")

        m = await db.get_member_with_user(chat_id, uid)
        cur_rank = await get_effective_rank(bot, db, config, chat_id, uid)
        ranks = await db.get_ranks(chat_id, ascending=False)
        rows = []
        for r in ranks:
            lvl = int(r["level"])
            if lvl == CREATOR_RANK_LEVEL:
                continue  # Создатель строго только для владельца!
            mark = "✅ " if lvl == int(cur_rank["level"]) else ""
            rows.append([
                InlineKeyboardButton(
                    text=f"{mark}{r['emoji']} [{lvl}] {r['name']}",
                    callback_data=f"adm:urank:{chat_id}:{uid}:{lvl}",
                )
            ])
        rows.append([InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")])
        await _safe_edit(
            callback,
            f"🎖 <b>Выбор ранга — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"Текущий ранг: {esc(cur_rank['emoji'])} <b>{esc(cur_rank['name'])}</b> [{cur_rank['level']}]\n"
            f"<i>(Ранг Создателя закреплён строго за владельцем беседы)</i>",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Брак участника -----
    if section == "umar" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            op = parts[4]
            if op == "div":
                await db.delete_marriage(chat_id, uid)
                await callback.answer("Брак расторгнут 💔")
            elif op == "days":
                await state.set_state(AdminInputStates.set_marriage_days)
                await state.update_data(adm_chat_id=chat_id, target_uid=uid)
                await _safe_edit(
                    callback,
                    "💍 Введите желаемый <b>стаж брака в днях</b> (например: <code>95</code> для Крепкого, <code>185</code> для Золотого, <code>370</code> для Лучшего брака SV):",
                    _cancel_kb(chat_id, f"adm:umar:{chat_id}:{uid}"),
                )
                return

        m = await db.get_member_with_user(chat_id, uid)
        marriage = await db.get_marriage(chat_id, uid)
        rows = []
        if marriage:
            dur = max(0, int(time.time()) - int(marriage["married_at"]))
            tier = get_marriage_tier(dur)
            info = (
                f"Пара: {user_mention(int(marriage['user1_id']), marriage['user1_name'])} ❤️ "
                f"{user_mention(int(marriage['user2_id']), marriage['user2_name'])}\n"
                f"Статус: <b>{tier.emoji} {esc(tier.title)}</b>\n"
                f"Стаж: <b>{format_duration_ru(dur)}</b>"
            )
            rows.append([InlineKeyboardButton(text="📅 Изменить стаж (дни)", callback_data=f"adm:umar:{chat_id}:{uid}:days")])
            rows.append([InlineKeyboardButton(text="💔 Принудительно развести", callback_data=f"adm:umar:{chat_id}:{uid}:div")])
        else:
            info = "<i>Участник не состоит в браке.</i>"

        rows.append([InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")])
        await _safe_edit(
            callback,
            f"💍 <b>Брак — {user_mention(uid, m['full_name'])}</b>\n\n{info}",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Модерация участника -----
    if section == "umod" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            op = parts[4]
            if op == "clrwarn":
                await db.set_member_fields(chat_id, uid, warns_count=0)
                await callback.answer("Предупреждения обнулены ✅")
            elif op == "unmute":
                try:
                    await restore_user_chat_permissions(bot, chat_id, uid)
                except TelegramAPIError:
                    pass
                await db.deactivate_punishments(chat_id, uid, "mute")
                await callback.answer("Мут снят 🔊")
            elif op == "unban":
                try:
                    await bot.unban_chat_member(chat_id=chat_id, user_id=uid, only_if_banned=True)
                except TelegramAPIError:
                    pass
                await db.deactivate_punishments(chat_id, uid, "ban")
                await callback.answer("Бан снят ✅")

        m = await db.get_member_with_user(chat_id, uid)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="♻️ Обнулить предупреждения", callback_data=f"adm:umod:{chat_id}:{uid}:clrwarn")],
                [
                    InlineKeyboardButton(text="🔊 Снять мут", callback_data=f"adm:umod:{chat_id}:{uid}:unmute"),
                    InlineKeyboardButton(text="✅ Снять бан", callback_data=f"adm:umod:{chat_id}:{uid}:unban"),
                ],
                [InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")],
            ]
        )
        await _safe_edit(
            callback,
            f"🛡 <b>Модерация — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"⚠️ Предупреждений: <b>{m['warns_count']}</b>",
            kb,
        )
        return

    # ----- Редактирование дня рождения участника владельцем -----
    if section == "ubd" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            op = parts[4]
            if op == "set":
                await state.set_state(AdminInputStates.set_user_birthday)
                await state.update_data(adm_chat_id=chat_id, target_uid=uid)
                await _safe_edit(
                    callback,
                    f"🎂 <b>Редактирование дня рождения участника <code>{uid}</code></b>\n\n"
                    f"Введите дату в формате <code>ДД.ММ</code> (например: <code>15.05</code>):",
                    _cancel_kb(chat_id, f"adm:ubd:{chat_id}:{uid}"),
                )
                return
            if op == "clr":
                await db.clear_birthday(chat_id, uid)
                await callback.answer("Дата рождения удалена 🗑")

        m = await db.get_member_with_user(chat_id, uid)
        bday_str = (
            format_birthday_date(int(m["birth_day"]), int(m["birth_month"]))
            if m.get("birth_day") is not None and m.get("birth_month") is not None
            else "<i>не указан</i>"
        )
        rows = [
            [InlineKeyboardButton(text="✏️ Задать / изменить дату (ДД.ММ)", callback_data=f"adm:ubd:{chat_id}:{uid}:set")]
        ]
        if m.get("birth_day") is not None:
            rows.append([InlineKeyboardButton(text="🗑 Очистить дату рождения", callback_data=f"adm:ubd:{chat_id}:{uid}:clr")])
        rows.append([InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")])
        await _safe_edit(
            callback,
            f"🎂 <b>День рождения — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"Текущая дата: <b>{bday_str}</b>\n\n"
            f"<i>Участник может установить дату только один раз. Владелец может исправить ошибку в любой момент.</i>",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Вкл/выкл анонимных признаний конкретному участнику -----
    if section == "ucnf" and len(parts) >= 4:
        uid = int(parts[3])
        m = await db.ensure_member(chat_id, uid)
        new_banned = 0 if int(m.get("confession_banned") or 0) == 1 else 1
        await db.set_member_fields(chat_id, uid, confession_banned=new_banned)
        await callback.answer(
            "Анонимные признания отключены для участника ❌"
            if new_banned
            else "Анонимные признания снова разрешены ✅"
        )
        text, kb = await _render_user_card(bot, db, config, chat_id, uid)
        await _safe_edit(callback, text, kb)
        return

    # ----- Персональный иммунитет от анти-мата и анти-рекламы -----
    if section == "uamex" and len(parts) >= 4:
        uid = int(parts[3])
        m = await db.ensure_member(chat_id, uid)
        new_ex = 0 if int(m.get("automod_exempt") or 0) == 1 else 1
        await db.set_member_fields(chat_id, uid, automod_exempt=new_ex)
        await callback.answer(
            "Выдан персональный иммунитет от анти-мата/рекламы ✅"
            if new_ex
            else "Персональный иммунитет снят ❌"
        )
        text, kb = await _render_user_card(bot, db, config, chat_id, uid)
        await _safe_edit(callback, text, kb)
        return

    # ----- Управление рангами -----
    if section == "ranks":
        ranks = await db.get_ranks(chat_id, ascending=False)
        rows = [[InlineKeyboardButton(text="➕ Создать новый ранг", callback_data=f"adm:rnew:{chat_id}")]]
        for r in ranks:
            lvl = int(r["level"])
            rows.append([
                InlineKeyboardButton(
                    text=f"{r['emoji']} [{lvl}] {r['name']}",
                    callback_data=f"adm:redit:{chat_id}:{lvl}",
                )
            ])
        rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])
        await _safe_edit(
            callback,
            "🎖 <b>Управление рангами беседы</b>\n\nВыберите ранг для переименования, настройки прав или удаления:",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    if section == "rnew":
        await state.set_state(AdminInputStates.create_rank)
        await state.update_data(adm_chat_id=chat_id)
        await _safe_edit(
            callback,
            "➕ <b>Создание нового ранга</b>\n\n"
            "Отправьте уровень (от 1 до 99) и название через пробел.\n"
            "<b>Пример:</b> <code>5 Куратор JailBreak</code>",
            _cancel_kb(chat_id, f"adm:ranks:{chat_id}"),
        )
        return

    if section == "redit" and len(parts) >= 4:
        lvl = int(parts[3])
        if len(parts) == 5:
            op = parts[4]
            if op == "ren":
                await state.set_state(AdminInputStates.rename_rank)
                await state.update_data(adm_chat_id=chat_id, rank_level=lvl)
                await _safe_edit(
                    callback,
                    f"✏️ Введите новое название для ранга уровня <code>{lvl}</code>:",
                    _cancel_kb(chat_id, f"adm:redit:{chat_id}:{lvl}"),
                )
                return
            if op == "emo":
                await state.set_state(AdminInputStates.set_rank_emoji)
                await state.update_data(adm_chat_id=chat_id, rank_level=lvl)
                await _safe_edit(
                    callback,
                    f"🎨 <b>Значок (смайлик) ранга уровня <code>{lvl}</code></b>\n\n"
                    f"Отправьте любой смайлик, который будет отображаться рядом с названием ранга "
                    f"(например: 🩷, 👑, 🔥, ⚡, 💎):",
                    _cancel_kb(chat_id, f"adm:redit:{chat_id}:{lvl}"),
                )
                return
            if op == "del":
                ok = await db.delete_rank(chat_id, lvl)
                if ok:
                    await callback.answer("Ранг удалён 🗑")
                    # Возврат к списку рангов
                    ranks = await db.get_ranks(chat_id, ascending=False)
                    rows = [[InlineKeyboardButton(text="➕ Создать новый ранг", callback_data=f"adm:rnew:{chat_id}")]]
                    for r in ranks:
                        rows.append([
                            InlineKeyboardButton(
                                text=f"{r['emoji']} [{r['level']}] {r['name']}",
                                callback_data=f"adm:redit:{chat_id}:{r['level']}",
                            )
                        ])
                    rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])
                    await _safe_edit(callback, "🎖 <b>Управление рангами беседы</b>", InlineKeyboardMarkup(inline_keyboard=rows))
                    return
                await callback.answer("❌ Этот ранг нельзя удалить.", show_alert=True)
                return
            if op in PERMISSION_KEYS:
                await db.toggle_rank_permission(chat_id, lvl, op)
                await callback.answer("Право обновлено ✅")

        rank = await db.get_rank(chat_id, lvl)
        if not rank:
            await callback.answer("Ранг не найден.", show_alert=True)
            return

        rows = [
            [
                InlineKeyboardButton(text="✏️ Переименовать", callback_data=f"adm:redit:{chat_id}:{lvl}:ren"),
                InlineKeyboardButton(text="🎨 Значок (смайлик)", callback_data=f"adm:redit:{chat_id}:{lvl}:emo"),
            ]
        ]
        if lvl not in (MEMBER_RANK_LEVEL, CREATOR_RANK_LEVEL):
            for pk in PERMISSION_KEYS:
                mark = "✅" if rank.get(pk) else "❌"
                rows.append([
                    InlineKeyboardButton(
                        text=f"{mark} {PERMISSION_LABELS[pk]}",
                        callback_data=f"adm:redit:{chat_id}:{lvl}:{pk}",
                    )
                ])
            rows.append([InlineKeyboardButton(text="🗑 Удалить ранг", callback_data=f"adm:redit:{chat_id}:{lvl}:del")])

        rows.append([InlineKeyboardButton(text="⬅️ К списку рангов", callback_data=f"adm:ranks:{chat_id}")])
        extra = (
            "\n<i>Ранг Создателя закреплён строго за владельцем и всегда имеет полные права.</i>"
            if lvl == CREATOR_RANK_LEVEL
            else ""
        )
        await _safe_edit(
            callback,
            f"🎖 <b>Редактирование ранга</b>\n\n"
            f"{esc(rank['emoji'])} <b>{esc(rank['name'])}</b> (уровень <code>{lvl}</code>){extra}",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Приветствие и Правила -----
    if section == "texts":
        if len(parts) == 4:
            op = parts[3]
            chat = await db.ensure_chat(chat_id)
            if op == "wtog":
                await db.update_chat_fields(chat_id, welcome_enabled=0 if chat["welcome_enabled"] else 1)
                await callback.answer("Статус приветствия изменён ✅")
            elif op == "wreset":
                await db.update_chat_fields(chat_id, welcome_text=None, welcome_enabled=1)
                await callback.answer("Приветствие сброшено к стандарту 🔄")
            elif op == "wdel":
                await db.update_chat_fields(chat_id, welcome_text="", welcome_enabled=0)
                await callback.answer("Приветствие удалено 🗑")
            elif op == "rreset":
                await db.update_chat_fields(chat_id, rules_text=None)
                await callback.answer("Правила сброшены к стандарту 🔄")
            elif op == "rdel":
                await db.update_chat_fields(chat_id, rules_text="")
                await callback.answer("Правила удалены 🗑")
            elif op == "wedit":
                await state.set_state(AdminInputStates.set_welcome)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    "👋 <b>Новый текст приветствия</b>\n\n"
                    "Отправьте новый текст. Доступные переменные:\n"
                    "<code>{name}</code>, <code>{username}</code>, <code>{chat}</code>, <code>{count}</code>, <code>{rules}</code>",
                    _cancel_kb(chat_id, f"adm:texts:{chat_id}"),
                )
                return
            elif op == "redit":
                await state.set_state(AdminInputStates.set_rules)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    "📜 <b>Новые правила беседы</b>\n\nОтправьте текст правил:",
                    _cancel_kb(chat_id, f"adm:texts:{chat_id}"),
                )
                return

        chat = await db.ensure_chat(chat_id)
        w_mark = "✅ Включено" if chat["welcome_enabled"] else "❌ Выключено"
        w_raw = chat["welcome_text"]
        w_custom = "Удалено" if w_raw == "" else ("Стандарт SchoolVips" if w_raw is None else "Свой текст")
        r_raw = chat["rules_text"]
        r_custom = "Удалены" if r_raw == "" else ("Стандарт SchoolVips" if r_raw is None else "Свои правила")

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=f"👋 Автоприветствие: {w_mark}", callback_data=f"adm:texts:{chat_id}:wtog")],
                [
                    InlineKeyboardButton(text="✏️ Приветствие", callback_data=f"adm:texts:{chat_id}:wedit"),
                    InlineKeyboardButton(text="🗑 Удалить", callback_data=f"adm:texts:{chat_id}:wdel"),
                    InlineKeyboardButton(text="🔄 Стандарт", callback_data=f"adm:texts:{chat_id}:wreset"),
                ],
                [
                    InlineKeyboardButton(text="✏️ Правила", callback_data=f"adm:texts:{chat_id}:redit"),
                    InlineKeyboardButton(text="🗑 Удалить", callback_data=f"adm:texts:{chat_id}:rdel"),
                    InlineKeyboardButton(text="🔄 Стандарт", callback_data=f"adm:texts:{chat_id}:rreset"),
                ],
                [InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")],
            ]
        )
        await _safe_edit(
            callback,
            f"👋 <b>Приветствие и 📜 Правила</b>\n\n"
            f"• Автоприветствие: <b>{w_mark}</b> ({w_custom})\n"
            f"• Правила беседы: <b>{r_custom}</b>",
            kb,
        )
        return

    # ----- Серверы CS 1.6 -----
    if section == "servers":
        if len(parts) == 4 and parts[3] == "add":
            await state.set_state(AdminInputStates.add_server)
            await state.update_data(adm_chat_id=chat_id)
            await _safe_edit(
                callback,
                "🖥 <b>Добавление сервера CS 1.6</b>\n\n"
                "Отправьте адрес в формате <code>IP:PORT [название]</code>:\n"
                "<b>Пример:</b> <code>46.174.50.100:27015 [JB] ПОБЕГ ИЗ ШКОЛЫ 12+</code>",
                _cancel_kb(chat_id, f"adm:servers:{chat_id}"),
            )
            return
        if len(parts) == 5 and parts[3] == "del":
            await db.remove_server(chat_id, int(parts[4]))
            await callback.answer("Сервер удалён 🗑")

        servers = await db.list_servers(chat_id)
        lines = ["🖥 <b>Серверы CS 1.6 проекта SchoolVips</b>\n"]
        rows = [[InlineKeyboardButton(text="➕ Добавить сервер (IP:PORT)", callback_data=f"adm:servers:{chat_id}:add")]]
        if not servers:
            lines.append("<i>Серверы ещё не добавлены. Можно добавить здесь или командой <code>+сервер IP</code>.</i>")
        else:
            for idx, s in enumerate(servers, start=1):
                addr = f"{s['host']}:{s['port']}"
                label = s["custom_name"] or addr
                lines.append(f"{idx}. <code>{esc(addr)}</code> — {esc(label)}")
                rows.append([
                    InlineKeyboardButton(
                        text=f"🗑 Удалить #{idx} ({addr})",
                        callback_data=f"adm:servers:{chat_id}:del:{s['id']}",
                    )
                ])
        rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])
        await _safe_edit(callback, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
        return

    # ----- Настройки бота и экономики -----
    if section == "cfg":
        chat = await db.ensure_chat(chat_id)
        if len(parts) == 4:
            op = parts[3]
            if op == "fun":
                await db.update_chat_fields(chat_id, fun_enabled=0 if chat["fun_enabled"] else 1)
                await callback.answer("Настройка веселья обновлена ✅")
            elif op == "mar":
                await db.update_chat_fields(chat_id, marriages_enabled=0 if chat["marriages_enabled"] else 1)
                await callback.answer("Настройка браков обновлена ✅")
            elif op == "stt":
                cur_stt = int(chat.get("voice_to_text_enabled", 1))
                await db.update_chat_fields(chat_id, voice_to_text_enabled=0 if cur_stt else 1)
                await callback.answer(
                    "Расшифровка ГС выключена 🔕" if cur_stt else "Расшифровка ГС включена 🎙"
                )
            elif op == "wact":
                nxt = "ban" if chat["warn_action"] == "mute" else "mute"
                await db.update_chat_fields(chat_id, warn_action=nxt)
                await callback.answer(f"Автонаказание за преды: {nxt} ✅")
            elif op == "winc":
                await db.update_chat_fields(chat_id, max_warns=min(10, int(chat["max_warns"]) + 1))
                await callback.answer("Лимит предов увеличен ✅")
            elif op == "wdec":
                await db.update_chat_fields(chat_id, max_warns=max(1, int(chat["max_warns"]) - 1))
                await callback.answer("Лимит предов уменьшен ✅")
            elif op == "dxp":
                await state.set_state(AdminInputStates.set_daily_xp)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"🎁 Введите количество <b>опыта (XP)</b> за <code>!награда</code> (сейчас: <b>{chat['daily_xp']}</b>):",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return
            elif op == "dcoins":
                await state.set_state(AdminInputStates.set_daily_coins)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"💰 Введите количество <b>SV-коинов</b> за <code>!награда</code> (сейчас: <b>{chat['daily_coins']}</b>):",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return
            elif op == "bjcd":
                cur_bj_cd = max(0, int(chat.get("blackjack_cooldown", DEFAULT_BLACKJACK_COOLDOWN)))
                await state.set_state(AdminInputStates.set_blackjack_cooldown)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"🃏 <b>Кулдаун игры «Блэкджек / 21 очко»</b>\n\n"
                    f"Сейчас: <b>{cur_bj_cd} сек.</b> ({format_duration_ru(cur_bj_cd) if cur_bj_cd > 0 else 'без КД'})\n\n"
                    f"Введите новый кулдаун в <b>секундах</b> (от <code>0</code> — без КД, до <code>86400</code>).\n"
                    f"<i>Примеры: <code>0</code> (выкл), <code>30</code> (30 сек), <code>60</code> (1 мин), <code>300</code> (5 мин).</i>",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return
            elif op == "crccd":
                cur_crc_cd = max(0, int(chat.get("crocodile_cooldown", DEFAULT_CROCODILE_COOLDOWN)))
                await state.set_state(AdminInputStates.set_crocodile_cooldown)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"🐊 <b>Кулдаун игры «Крокодил»</b>\n\n"
                    f"Сейчас: <b>{cur_crc_cd} сек.</b> ({format_duration_ru(cur_crc_cd) if cur_crc_cd > 0 else 'без КД'})\n\n"
                    f"Введите новый кулдаун между раундами в <b>секундах</b> (от <code>0</code> — без КД, до <code>86400</code>).\n"
                    f"<i>Примеры: <code>0</code> (выкл), <code>60</code> (1 мин), <code>180</code> (3 мин), <code>300</code> (5 мин).</i>",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return
            elif op == "mncd":
                cur_mn_cd = max(0, int(chat.get("mines_cooldown", DEFAULT_MINES_COOLDOWN)))
                await state.set_state(AdminInputStates.set_mines_cooldown)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"💣 <b>Кулдаун игры «Сапёр»</b>\n\n"
                    f"Сейчас: <b>{cur_mn_cd} сек.</b> ({format_duration_ru(cur_mn_cd) if cur_mn_cd > 0 else 'без КД'})\n\n"
                    f"Введите новый кулдаун в <b>секундах</b> (от <code>0</code> — без КД, до <code>86400</code>).\n"
                    f"<i>Примеры: <code>0</code> (выкл), <code>30</code> (30 сек), <code>60</code> (1 мин), <code>300</code> (5 мин).</i>",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return
            elif op == "rrcd":
                cur_rr_cd = max(0, int(chat.get("russian_roulette_cooldown", DEFAULT_RUSSIAN_ROULETTE_COOLDOWN)))
                await state.set_state(AdminInputStates.set_rr_cooldown)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"🔫 <b>Кулдаун игры «Русская рулетка»</b>\n\n"
                    f"Сейчас: <b>{cur_rr_cd} сек.</b> ({format_duration_ru(cur_rr_cd) if cur_rr_cd > 0 else 'без КД'})\n\n"
                    f"Введите новый кулдаун между партиями в <b>секундах</b> (от <code>0</code> — без КД, до <code>86400</code>).\n"
                    f"<i>Примеры: <code>0</code> (выкл), <code>60</code> (1 мин), <code>180</code> (3 мин), <code>300</code> (5 мин).</i>",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return
            elif op == "rtcd":
                cur_rt_cd = max(0, int(chat.get("riot_cooldown", DEFAULT_RIOT_COOLDOWN)))
                await state.set_state(AdminInputStates.set_riot_cooldown)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"🚨 <b>Общий КД ивента «Бунт на зоне»</b>\n\n"
                    f"Сейчас: <b>{cur_rt_cd} сек.</b> ({format_duration_ru(cur_rt_cd) if cur_rt_cd > 0 else 'без КД'})\n"
                    f"<i>КД распространяется на ВСЮ беседу сразу после запуска !бунт.</i>\n\n"
                    f"Введите новый кулдаун в <b>секундах</b> (от <code>0</code> до <code>86400</code>).\n"
                    f"<i>Примеры: <code>600</code> (10 мин), <code>1800</code> (30 мин), <code>3600</code> (1 час).</i>",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return
            elif op == "rtrew":
                cur_rt_rew = max(0, int(chat.get("riot_reward", DEFAULT_RIOT_REWARD)))
                await state.set_state(AdminInputStates.set_riot_reward)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"💰 <b>Награда за победу в «Бунте на зоне»</b>\n\n"
                    f"Сейчас: <b>{format_coins(cur_rt_rew)}</b> каждому участнику при победе.\n\n"
                    f"Введите новую награду в <b>SV-коинах</b> (от <code>0</code> до <code>100000</code>):",
                    _cancel_kb(chat_id, f"adm:cfg:{chat_id}"),
                )
                return

        chat = await db.ensure_chat(chat_id)
        fun_s = "✅ Вкл" if chat["fun_enabled"] else "❌ Выкл"
        mar_s = "✅ Вкл" if chat["marriages_enabled"] else "❌ Выкл"
        stt_s = "✅ Вкл" if chat.get("voice_to_text_enabled", 1) else "❌ Выкл"
        bj_cd = max(0, int(chat.get("blackjack_cooldown", DEFAULT_BLACKJACK_COOLDOWN)))
        bj_cd_s = format_duration_ru(bj_cd, compact=True) if bj_cd > 0 else "без КД"
        crc_cd = max(0, int(chat.get("crocodile_cooldown", DEFAULT_CROCODILE_COOLDOWN)))
        crc_cd_s = format_duration_ru(crc_cd, compact=True) if crc_cd > 0 else "без КД"
        mn_cd = max(0, int(chat.get("mines_cooldown", DEFAULT_MINES_COOLDOWN)))
        mn_cd_s = format_duration_ru(mn_cd, compact=True) if mn_cd > 0 else "без КД"
        rr_cd = max(0, int(chat.get("russian_roulette_cooldown", DEFAULT_RUSSIAN_ROULETTE_COOLDOWN)))
        rr_cd_s = format_duration_ru(rr_cd, compact=True) if rr_cd > 0 else "без КД"
        rt_cd = max(0, int(chat.get("riot_cooldown", DEFAULT_RIOT_COOLDOWN)))
        rt_cd_s = format_duration_ru(rt_cd, compact=True) if rt_cd > 0 else "без КД"
        rt_rew = max(0, int(chat.get("riot_reward", DEFAULT_RIOT_REWARD)))
        w_act = "🔇 Мут (24ч)" if chat["warn_action"] == "mute" else "🔨 Бан"

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text=f"🎮 Веселье: {fun_s}", callback_data=f"adm:cfg:{chat_id}:fun"),
                    InlineKeyboardButton(text=f"💍 Браки: {mar_s}", callback_data=f"adm:cfg:{chat_id}:mar"),
                ],
                [
                    InlineKeyboardButton(text=f"🎙 Расшифровка ГС: {stt_s}", callback_data=f"adm:cfg:{chat_id}:stt"),
                ],
                [
                    InlineKeyboardButton(text=f"🃏 КД 21: {bj_cd_s}", callback_data=f"adm:cfg:{chat_id}:bjcd"),
                    InlineKeyboardButton(text=f"🐊 КД Крокодила: {crc_cd_s}", callback_data=f"adm:cfg:{chat_id}:crccd"),
                ],
                [
                    InlineKeyboardButton(text=f"💣 КД Сапёра: {mn_cd_s}", callback_data=f"adm:cfg:{chat_id}:mncd"),
                    InlineKeyboardButton(text=f"🔫 КД Рус.рул: {rr_cd_s}", callback_data=f"adm:cfg:{chat_id}:rrcd"),
                ],
                [
                    InlineKeyboardButton(text=f"🚨 КД Бунта: {rt_cd_s}", callback_data=f"adm:cfg:{chat_id}:rtcd"),
                    InlineKeyboardButton(text=f"💰 Приз Бунта: {rt_rew} SV", callback_data=f"adm:cfg:{chat_id}:rtrew"),
                ],
                [
                    InlineKeyboardButton(text=f"🎁 !награда XP: {chat['daily_xp']}", callback_data=f"adm:cfg:{chat_id}:dxp"),
                    InlineKeyboardButton(text=f"💰 !награда SV: {chat['daily_coins']}", callback_data=f"adm:cfg:{chat_id}:dcoins"),
                ],
                [
                    InlineKeyboardButton(text="➖ Пред", callback_data=f"adm:cfg:{chat_id}:wdec"),
                    InlineKeyboardButton(text=f"⚠️ Лимит: {chat['max_warns']}", callback_data=f"adm:cfg:{chat_id}"),
                    InlineKeyboardButton(text="➕ Пред", callback_data=f"adm:cfg:{chat_id}:winc"),
                ],
                [InlineKeyboardButton(text=f"⚖️ За лимит предов: {w_act}", callback_data=f"adm:cfg:{chat_id}:wact")],
                [InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")],
            ]
        )
        await _safe_edit(
            callback,
            f"⚙️ <b>Настройки бота и экономики</b>\n\n"
            f"• 🎮 Модуль веселья и питомцев: <b>{fun_s}</b>\n"
            f"• 💍 Модуль браков: <b>{mar_s}</b>\n"
            f"• 🎙 Авторасшифровка голосовых (ГС → текст): <b>{stt_s}</b>\n"
            f"• 🃏 КД Блэкджека (21 очко): <b>{bj_cd_s}</b>\n"
            f"• 🐊 КД Крокодила: <b>{crc_cd_s}</b>\n"
            f"• 💣 КД Сапёра: <b>{mn_cd_s}</b>\n"
            f"• 🔫 КД Русской рулетки: <b>{rr_cd_s}</b>\n"
            f"• 🚨 КД Бунта (общий): <b>{rt_cd_s}</b> • Приз: <b>{format_coins(rt_rew)}</b>\n"
            f"• 🎁 Ежедневная <code>!награда</code>: <b>+{chat['daily_xp']} XP</b> и <b>+{chat['daily_coins']} SV</b>\n"
            f"• ⚠️ Лимит предупреждений: <b>{chat['max_warns']}</b> → <b>{w_act}</b>",
            kb,
        )
        return

    # ----- Предвыдача роли в Мафии конкретному участнику -----
    if section == "umaf" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            role_choice = parts[4]
            if role_choice == "clear":
                await db.delete_mafia_preset_role(chat_id, uid)
                await callback.answer("Предвыдача роли сброшена ♻️")
            elif role_choice in MAFIA_ROLES:
                await db.set_mafia_preset_role(chat_id, uid, role_choice, callback.from_user.id)
                r_info = MAFIA_ROLES[role_choice]
                await callback.answer(f"Назначена роль: {r_info.emoji} {r_info.name} ✅")

        m = await db.get_member_with_user(chat_id, uid)
        presets = await db.get_mafia_preset_roles(chat_id)
        cur_key = presets.get(uid)
        cur_str = (
            f"{MAFIA_ROLES[cur_key].emoji} <b>{esc(MAFIA_ROLES[cur_key].name)}</b>"
            if cur_key and cur_key in MAFIA_ROLES
            else "<i>Случайно (не задана)</i>"
        )
        rows: list[list[InlineKeyboardButton]] = []
        pair: list[InlineKeyboardButton] = []
        for rk, rinfo in MAFIA_ROLES.items():
            mark = "✅ " if cur_key == rk else ""
            pair.append(
                InlineKeyboardButton(
                    text=f"{mark}{rinfo.emoji} {rinfo.name}",
                    callback_data=f"adm:umaf:{chat_id}:{uid}:{rk}",
                )
            )
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        if cur_key:
            rows.append([
                InlineKeyboardButton(
                    text="♻️ Сбросить предвыдачу (случайная роль)",
                    callback_data=f"adm:umaf:{chat_id}:{uid}:clear",
                )
            ])
        rows.append([InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")])
        await _safe_edit(
            callback,
            f"🎭 <b>Предвыдача роли в Мафии — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"Текущая предвыдача: {cur_str}\n\n"
            f"<i>Участник получит выбранную роль на ближайшей игре <code>!мафия</code>, "
            f"если присоединится к ней (после старта предвыдача сбрасывается).</i>",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Обзор всех предвыданных ролей Мафии -----
    if section == "mafia":
        if len(parts) == 5 and parts[3] == "del":
            await db.delete_mafia_preset_role(chat_id, int(parts[4]))
            await callback.answer("Предвыдача удалена 🗑")

        detailed = await db.list_mafia_preset_roles_detailed(chat_id)
        lines = [
            "🎭 <b>Мафия — Предварительная выдача ролей</b>\n",
            "Здесь отображаются роли, заранее назначенные вами на следующую партию <code>!мафия</code>:\n",
        ]
        rows = [
            [InlineKeyboardButton(text="👤 Выбрать участника для выдачи роли", callback_data=f"adm:users:{chat_id}:0")]
        ]
        if not detailed:
            lines.append("<i>Сейчас предвыданных ролей нет — все роли раздаются случайно.</i>")
        else:
            for item in detailed:
                uid = int(item["user_id"])
                uname = item["full_name"] or f"ID {uid}"
                rk = item["role_key"]
                rinfo = MAFIA_ROLES.get(rk)
                rlabel = f"{rinfo.emoji} {rinfo.name}" if rinfo else rk
                lines.append(f"• {user_mention(uid, uname)} → <b>{esc(rlabel)}</b>")
                rows.append([
                    InlineKeyboardButton(
                        text=f"🗑 Снять ({uname[:18]}: {rlabel})",
                        callback_data=f"adm:mafia:{chat_id}:del:{uid}",
                    )
                ])
        rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])
        await _safe_edit(callback, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
        return

    # ----- Предвыдача роли в Суде SchoolVips конкретному участнику -----
    if section == "ucrt" and len(parts) >= 4:
        uid = int(parts[3])
        if len(parts) == 5:
            role_choice = parts[4]
            if role_choice == "clear":
                await db.delete_court_preset_role(chat_id, uid)
                await callback.answer("Предвыдача роли в Суде сброшена ♻️")
            elif role_choice in COURT_ROLES:
                await db.set_court_preset_role(chat_id, uid, role_choice, callback.from_user.id)
                r_info = COURT_ROLES[role_choice]
                await callback.answer(f"Назначена роль в Суде: {r_info.emoji} {r_info.name} ✅")

        m = await db.get_member_with_user(chat_id, uid)
        presets = await db.get_court_preset_roles(chat_id)
        cur_key = presets.get(uid)
        cur_str = (
            f"{COURT_ROLES[cur_key].emoji} <b>{esc(COURT_ROLES[cur_key].name)}</b>"
            if cur_key and cur_key in COURT_ROLES
            else "<i>Случайно (не задана)</i>"
        )
        rows = []
        pair = []
        for rk, rinfo in COURT_ROLES.items():
            mark = "✅ " if cur_key == rk else ""
            pair.append(
                InlineKeyboardButton(
                    text=f"{mark}{rinfo.emoji} {rinfo.name}",
                    callback_data=f"adm:ucrt:{chat_id}:{uid}:{rk}",
                )
            )
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        if cur_key:
            rows.append([
                InlineKeyboardButton(
                    text="♻️ Сбросить предвыдачу (случайная роль)",
                    callback_data=f"adm:ucrt:{chat_id}:{uid}:clear",
                )
            ])
        rows.append([InlineKeyboardButton(text="⬅️ К участнику", callback_data=f"adm:user:{chat_id}:{uid}")])
        await _safe_edit(
            callback,
            f"⚖️ <b>Предвыдача роли в Суде SchoolVips — {user_mention(uid, m['full_name'])}</b>\n\n"
            f"Текущая предвыдача: {cur_str}\n\n"
            f"<i>Участник гарантированно получит выбранную роль на ближайшем заседании <code>!суд</code>, "
            f"если присоединится к нему (после старта предвыдача сбрасывается).</i>",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Обзор всех предвыданных ролей Суда SchoolVips -----
    if section == "court":
        if len(parts) == 5 and parts[3] == "del":
            await db.delete_court_preset_role(chat_id, int(parts[4]))
            await callback.answer("Предвыдача удалена 🗑")

        detailed = await db.list_court_preset_roles_detailed(chat_id)
        lines = [
            "⚖️ <b>Суд SchoolVips — Предварительная выдача ролей</b>\n",
            "Здесь отображаются роли, заранее назначенные вами на ближайшее заседание <code>!суд</code>:\n",
        ]
        rows = [
            [InlineKeyboardButton(text="👤 Выбрать участника для выдачи роли", callback_data=f"adm:users:{chat_id}:0")]
        ]
        if not detailed:
            lines.append("<i>Сейчас предвыданных ролей нет — все роли раздаются случайно.</i>")
        else:
            for item in detailed:
                uid = int(item["user_id"])
                uname = item["full_name"] or f"ID {uid}"
                rk = item["role_key"]
                rinfo = COURT_ROLES.get(rk)
                rlabel = f"{rinfo.emoji} {rinfo.name}" if rinfo else rk
                lines.append(f"• {user_mention(uid, uname)} → <b>{esc(rlabel)}</b>")
                rows.append([
                    InlineKeyboardButton(
                        text=f"🗑 Снять ({uname[:18]}: {rlabel})",
                        callback_data=f"adm:court:{chat_id}:del:{uid}",
                    )
                ])
        rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])
        await _safe_edit(callback, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
        return

    # ----- Автомодерация: Анти-бот капча, Анти-реклама, Стоп-слова и Признания -----
    if section == "amod":
        chat = await db.ensure_chat(chat_id)
        if len(parts) >= 4:
            op = parts[3]
            if op == "cap":
                cur_cap = int(chat.get("captcha_enabled", 1))
                await db.update_chat_fields(chat_id, captcha_enabled=0 if cur_cap else 1)
                await callback.answer(
                    "Анти-бот капча выключена ❌" if cur_cap else "Анти-бот капча включена ✅"
                )
            elif op == "cnfunban" and len(parts) == 5 and parts[4].isdigit():
                await db.set_member_fields(chat_id, int(parts[4]), confession_banned=0)
                await callback.answer("Признания снова разрешены ✅")
                op = "cnfban"
            elif op == "ad":
                await db.update_chat_fields(chat_id, anti_ad_enabled=0 if chat.get("anti_ad_enabled") else 1)
                await callback.answer("Анти-реклама обновлена ✅")
            elif op == "adact":
                cur_a = str(chat.get("anti_ad_action") or "delete")
                nxt = AUTOMOD_ACTIONS[(AUTOMOD_ACTIONS.index(cur_a) + 1) % len(AUTOMOD_ACTIONS)] if cur_a in AUTOMOD_ACTIONS else "delete"
                await db.update_chat_fields(chat_id, anti_ad_action=nxt)
                await callback.answer(f"Действие: {AUTOMOD_ACTION_LABELS[nxt]}")
            elif op == "adwl":
                cur_wl = str(chat.get("anti_ad_whitelist") or "").strip() or "пусто"
                await state.set_state(AdminInputStates.set_ad_whitelist)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    f"✅ <b>Белый список ссылок (Анти-реклама)</b>\n\n"
                    f"Сейчас разрешены: <code>{esc(cur_wl)}</code>\n\n"
                    f"Отправьте разрешённые домены/каналы через запятую или пробел "
                    f"(например: <code>schoolvips, t.me/schoolvips</code>).\n"
                    f"Отправьте <code>-</code> чтобы очистить белый список.",
                    _cancel_kb(chat_id, f"adm:amod:{chat_id}"),
                )
                return
            elif op == "sw":
                await db.update_chat_fields(chat_id, stopwords_enabled=0 if chat.get("stopwords_enabled") else 1)
                await callback.answer("Фильтр стоп-слов обновлён ✅")
            elif op == "swact":
                cur_a = str(chat.get("stopwords_action") or "delete")
                nxt = AUTOMOD_ACTIONS[(AUTOMOD_ACTIONS.index(cur_a) + 1) % len(AUTOMOD_ACTIONS)] if cur_a in AUTOMOD_ACTIONS else "delete"
                await db.update_chat_fields(chat_id, stopwords_action=nxt)
                await callback.answer(f"Действие: {AUTOMOD_ACTION_LABELS[nxt]}")
            elif op == "swadd":
                await state.set_state(AdminInputStates.add_stopwords)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    "🤬 <b>Добавление стоп-слов</b>\n\n"
                    "Отправьте запрещённые слова или фразы через запятую или с новой строки.\n"
                    "<i>Подсказка: звёздочка в конце (<code>нах*</code>) учитывает встроенный словарь мирных исключений (например «находить» НЕ удаляется!).</i>",
                    _cancel_kb(chat_id, f"adm:amod:{chat_id}:swlist:0"),
                )
                return
            elif op == "swrem":
                await state.set_state(AdminInputStates.remove_stopword)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    "🔍 <b>Удалить стоп-слово текстом</b>\n\n"
                    "Отправьте точное слово (или несколько слов через запятую), которые нужно убрать из списка:",
                    _cancel_kb(chat_id, f"adm:amod:{chat_id}:swlist:0"),
                )
                return
            elif op == "swpreset":
                added = await db.add_stopwords(
                    chat_id, list(DEFAULT_RUSSIAN_PROFANITY_WORDS), callback.from_user.id
                )
                await callback.answer(f"Загружено {added} матерных слов в базу ✅", show_alert=True)
                op = "swlist"
            elif op == "swdel" and len(parts) >= 5 and parts[4].isdigit():
                words = await db.list_stopwords(chat_id)
                idx_w = int(parts[4])
                if 0 <= idx_w < len(words):
                    await db.remove_stopword(chat_id, words[idx_w])
                    await callback.answer(f"Удалено: {words[idx_w]} 🗑")
                op = "swlist"
            elif op == "swclr":
                await db.clear_stopwords(chat_id)
                await callback.answer("Все стоп-слова очищены 🗑")
                op = "swlist"
            elif op == "exdel" and len(parts) == 5 and parts[4].isdigit():
                await db.set_member_fields(chat_id, int(parts[4]), automod_exempt=0)
                await callback.answer("Персональный иммунитет снят ❌")
                op = "exusers"
            elif op == "exinc":
                cur_ex = int(chat.get("automod_exempt_rank", 1))
                await db.update_chat_fields(chat_id, automod_exempt_rank=min(CREATOR_RANK_LEVEL, cur_ex + 1))
                await callback.answer("Порог иммунитета увеличен ✅")
            elif op == "exdec":
                cur_ex = int(chat.get("automod_exempt_rank", 1))
                await db.update_chat_fields(chat_id, automod_exempt_rank=max(1, cur_ex - 1))
                await callback.answer("Порог иммунитета уменьшен ✅")

            if op == "exusers":
                exempt_list = await db.list_automod_exempt_members(chat_id)
                lines = [
                    f"🛡 <b>Персональный иммунитет от анти-мата/рекламы ({len(exempt_list)}):</b>\n",
                    "Эти участники НЕ проверяются анти-матом и анти-рекламой даже без ранга.\n"
                    "Чтобы выдать иммунитет новому игроку — откройте его в <b>👤 Участники</b>.\n",
                ]
                rows = [
                    [InlineKeyboardButton(text="👤 Выбрать участника для выдачи", callback_data=f"adm:users:{chat_id}:0")]
                ]
                if not exempt_list:
                    lines.append("<i>Персональный иммунитет пока никому не выдан.</i>")
                else:
                    for ex_u in exempt_list[:20]:
                        euid = int(ex_u["user_id"])
                        ename = (ex_u.get("nickname") or ex_u.get("full_name") or f"ID {euid}")[:22]
                        lines.append(f"• {esc(ename)} (<code>{euid}</code>)")
                        rows.append([
                            InlineKeyboardButton(
                                text=f"❌ Снять иммунитет: {ename}",
                                callback_data=f"adm:amod:{chat_id}:exdel:{euid}",
                            )
                        ])
                rows.append([InlineKeyboardButton(text="⬅️ Назад в Автомодерацию", callback_data=f"adm:amod:{chat_id}")])
                await _safe_edit(callback, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
                return

            if op == "cnfban":
                banned = await db.list_confession_banned_members(chat_id)
                lines = [
                    f"💌 <b>Запрет анонимных признаний ({len(banned)}):</b>\n",
                    "Чтобы отключить признания конкретному участнику, откройте его карточку в разделе <b>👤 Участники</b>.\n",
                ]
                rows = [
                    [InlineKeyboardButton(text="👤 Выбрать участника", callback_data=f"adm:users:{chat_id}:0")]
                ]
                if not banned:
                    lines.append("<i>Сейчас никому не запрещено отправлять анонимные признания.</i>")
                else:
                    for b in banned[:20]:
                        buid = int(b["user_id"])
                        bname = (b.get("nickname") or b.get("full_name") or f"ID {buid}")[:22]
                        lines.append(f"• {esc(bname)} (<code>{buid}</code>)")
                        rows.append([
                            InlineKeyboardButton(
                                text=f"✅ Разрешить: {bname}",
                                callback_data=f"adm:amod:{chat_id}:cnfunban:{buid}",
                            )
                        ])
                rows.append([InlineKeyboardButton(text="⬅️ Назад в Автомодерацию", callback_data=f"adm:amod:{chat_id}")])
                await _safe_edit(callback, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
                return

            if op == "swlist":
                words = await db.list_stopwords(chat_id)
                per_page = 12
                sw_page = 0
                if parts[3] == "swlist" and len(parts) == 5 and parts[4].isdigit():
                    sw_page = int(parts[4])
                elif parts[3] == "swdel" and len(parts) == 6 and parts[5].isdigit():
                    sw_page = int(parts[5])
                total_pages = max(1, (len(words) + per_page - 1) // per_page)
                sw_page = max(0, min(sw_page, total_pages - 1))
                start_i = sw_page * per_page
                chunk = words[start_i : start_i + per_page]

                lines = [
                    f"🤬 <b>Список стоп-слов беседы ({len(words)} шт.)</b> — стр. {sw_page + 1}/{total_pages}\n",
                    "<i>Словарь безопасных исключений активен (мирные слова вроде «находить» не удаляются).</i>\n",
                ]
                rows = [
                    [
                        InlineKeyboardButton(text="➕ Добавить слова", callback_data=f"adm:amod:{chat_id}:swadd"),
                        InlineKeyboardButton(text="🔍 Удалить текстом", callback_data=f"adm:amod:{chat_id}:swrem"),
                    ],
                    [
                        InlineKeyboardButton(
                            text=f"🤬 Загрузить базу мата ({len(DEFAULT_RUSSIAN_PROFANITY_WORDS)} слов)",
                            callback_data=f"adm:amod:{chat_id}:swpreset",
                        )
                    ],
                ]
                if not words:
                    lines.append("<i>Список пуст. Нажмите «Загрузить базу мата» или добавьте слова вручную.</i>")
                else:
                    lines.append(", ".join(f"<code>{esc(w)}</code>" for w in chunk))
                    pair = []
                    for offset_i, w in enumerate(chunk):
                        real_idx = start_i + offset_i
                        pair.append(
                            InlineKeyboardButton(
                                text=f"🗑 {w[:18]}",
                                callback_data=f"adm:amod:{chat_id}:swdel:{real_idx}:{sw_page}",
                            )
                        )
                        if len(pair) == 2:
                            rows.append(pair)
                            pair = []
                    if pair:
                        rows.append(pair)
                    if total_pages > 1:
                        nav = []
                        if sw_page > 0:
                            nav.append(
                                InlineKeyboardButton(
                                    text="◀️ Назад", callback_data=f"adm:amod:{chat_id}:swlist:{sw_page - 1}"
                                )
                            )
                        if sw_page + 1 < total_pages:
                            nav.append(
                                InlineKeyboardButton(
                                    text="Вперёд ▶️", callback_data=f"adm:amod:{chat_id}:swlist:{sw_page + 1}"
                                )
                            )
                        if nav:
                            rows.append(nav)
                    rows.append([InlineKeyboardButton(text="💥 Очистить все стоп-слова", callback_data=f"adm:amod:{chat_id}:swclr")])
                rows.append([InlineKeyboardButton(text="⬅️ Назад в Автомодерацию", callback_data=f"adm:amod:{chat_id}")])
                await _safe_edit(callback, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
                return

        chat = await db.ensure_chat(chat_id)
        words = await db.list_stopwords(chat_id)
        cnf_banned = await db.list_confession_banned_members(chat_id)
        exempt_users = await db.list_automod_exempt_members(chat_id)
        cap_s = "✅ Вкл" if int(chat.get("captcha_enabled", 1)) == 1 else "❌ Выкл"
        ad_s = "✅ Вкл" if chat.get("anti_ad_enabled") else "❌ Выкл"
        ad_act = AUTOMOD_ACTION_LABELS.get(str(chat.get("anti_ad_action") or "delete"), "🗑 Только удалить")
        wl = str(chat.get("anti_ad_whitelist") or "").strip() or "не задан"
        sw_s = "✅ Вкл" if chat.get("stopwords_enabled") else "❌ Выкл"
        sw_act = AUTOMOD_ACTION_LABELS.get(str(chat.get("stopwords_action") or "delete"), "🗑 Только удалить")
        ex_lvl = int(chat.get("automod_exempt_rank", 1))

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=f"🤖 Анти-бот капча: {cap_s}", callback_data=f"adm:amod:{chat_id}:cap")],
                [InlineKeyboardButton(text=f"🚫 Анти-реклама: {ad_s}", callback_data=f"adm:amod:{chat_id}:ad")],
                [
                    InlineKeyboardButton(text=f"⚖️ Реклама: {ad_act}", callback_data=f"adm:amod:{chat_id}:adact"),
                    InlineKeyboardButton(text="✅ Белый список", callback_data=f"adm:amod:{chat_id}:adwl"),
                ],
                [InlineKeyboardButton(text=f"🤬 Стоп-слова ({len(words)}): {sw_s}", callback_data=f"adm:amod:{chat_id}:sw")],
                [
                    InlineKeyboardButton(text=f"⚖️ Слова: {sw_act}", callback_data=f"adm:amod:{chat_id}:swact"),
                    InlineKeyboardButton(text="📋 Управление словами", callback_data=f"adm:amod:{chat_id}:swlist:0"),
                ],
                [
                    InlineKeyboardButton(text=f"💌 Баны признаний ({len(cnf_banned)})", callback_data=f"adm:amod:{chat_id}:cnfban"),
                    InlineKeyboardButton(text=f"🛡 Иммун. игроков ({len(exempt_users)})", callback_data=f"adm:amod:{chat_id}:exusers"),
                ],
                [
                    InlineKeyboardButton(text="➖ Иммун.", callback_data=f"adm:amod:{chat_id}:exdec"),
                    InlineKeyboardButton(text=f"🎖 Иммунитет с ранга [{ex_lvl}]", callback_data=f"adm:amod:{chat_id}"),
                    InlineKeyboardButton(text="➕ Иммун.", callback_data=f"adm:amod:{chat_id}:exinc"),
                ],
                [InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")],
            ]
        )
        await _safe_edit(
            callback,
            f"🛡 <b>Автомодерация и Защита беседы</b>\n\n"
            f"• 🤖 Анти-бот капча при входе: <b>{cap_s}</b>\n"
            f"• 🚫 Анти-реклама (ссылки/каналы): <b>{ad_s}</b>\n"
            f"  └ Действие: <b>{ad_act}</b>\n"
            f"  └ Белый список: <code>{esc(wl)}</code>\n"
            f"• 🤬 Фильтр стоп-слов: <b>{sw_s}</b> (слов в базе: <b>{len(words)}</b>)\n"
            f"  └ Действие: <b>{sw_act}</b>\n"
            f"• 💌 Отключены признания у: <b>{len(cnf_banned)}</b> уч.\n"
            f"• 🛡 Персональный иммунитет выдан: <b>{len(exempt_users)}</b> уч.\n"
            f"• 🎖 Иммунитет по рангу: от <b>[{ex_lvl}]</b> и выше (владелец всегда с иммунитетом)",
            kb,
        )
        return

    # ----- Лог-канал администрации и выбор админов для логов в ЛС -----
    if section == "logs":
        chat = await db.ensure_chat(chat_id)
        if len(parts) == 4:
            op = parts[3]
            if op == "setch":
                await state.set_state(AdminInputStates.set_log_chat)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    "📢 <b>Настройка лог-канала / лог-чата</b>\n\n"
                    "Добавьте бота администратором в ваш закрытый лог-канал (или админ-чат) "
                    "и отправьте сюда его числовой <code>ID</code> (например: <code>-1001234567890</code>).\n"
                    "Чтобы отключить лог-канал, отправьте <code>0</code>.",
                    _cancel_kb(chat_id, f"adm:logs:{chat_id}"),
                )
                return
            if op == "clrch":
                await db.update_chat_fields(chat_id, log_chat_id=None)
                await callback.answer("Лог-канал отвязан 🗑")
            elif op == "test":
                await send_moderation_log(
                    bot,
                    db,
                    chat_id,
                    admin_id=callback.from_user.id,
                    admin_name=callback.from_user.full_name,
                    target_id=callback.from_user.id,
                    target_name=callback.from_user.full_name,
                    action_label="🧪 Тестовый лог администрации",
                    duration_seconds=900,
                    reason="Проверка доставки логов в канал и ЛС",
                )
                await callback.answer("✅ Тестовый лог отправлен в канал и выбранным админам!", show_alert=True)

        chat = await db.ensure_chat(chat_id)
        log_ch = chat.get("log_chat_id")
        ch_str = f"<code>{log_ch}</code> ✅" if log_ch else "<i>не задан</i>"
        recs = await db.list_admin_log_recipients_detailed(chat_id)
        if recs:
            rec_lines = "\n".join(
                f"  • {esc(r.get('nickname') or r.get('full_name') or str(r['user_id']))} (<code>{r['user_id']}</code>)"
                for r in recs
            )
        else:
            rec_lines = "  <i>Никто не выбран</i>"

        rows = [
            [InlineKeyboardButton(text="📢 Задать ID лог-канала/чата", callback_data=f"adm:logs:{chat_id}:setch")],
            [InlineKeyboardButton(text=f"👥 Выбрать админов для логов в ЛС ({len(recs)})", callback_data=f"adm:logdm:{chat_id}")],
        ]
        if log_ch:
            rows.append([InlineKeyboardButton(text="❌ Отвязать лог-канал", callback_data=f"adm:logs:{chat_id}:clrch")])
        if log_ch or recs:
            rows.append([InlineKeyboardButton(text="🧪 Отправить тестовый лог", callback_data=f"adm:logs:{chat_id}:test")])
        rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])

        await _safe_edit(
            callback,
            f"📋 <b>Лог-канал и уведомления администрации</b>\n\n"
            f"• 📢 Лог-канал / чат: {ch_str}\n"
            f"• 📩 Получают логи в ЛС от бота (<b>{len(recs)}</b>):\n{rec_lines}\n\n"
            f"<i>В каждый лог попадают: ник и ID админа, ник и ID нарушителя, вид наказания, срок, причина и время (МСК). "
            f"Чтобы получать логи в ЛС, админ должен предварительно написать боту <code>/start</code>.</i>",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    if section == "logdm":
        if len(parts) == 4 and parts[3] == "add":
            await state.set_state(AdminInputStates.add_log_recipient)
            await state.update_data(adm_chat_id=chat_id)
            await _safe_edit(
                callback,
                "➕ <b>Добавить получателя логов в ЛС</b>\n\n"
                "Отправьте <code>@username</code> или числовой <code>Telegram ID</code> администратора:",
                _cancel_kb(chat_id, f"adm:logdm:{chat_id}"),
            )
            return
        if len(parts) == 5 and parts[3] == "tog" and parts[4].isdigit():
            enabled = await db.toggle_admin_log_recipient(chat_id, int(parts[4]))
            await callback.answer("Логи в ЛС включены ✅" if enabled else "Логи в ЛС отключены ❌")

        active_ids = set(await db.list_admin_log_recipients(chat_id))
        staff = await db.list_chat_staff_candidates(chat_id, config.owner_ids)
        # Добавляем также вручную добавленных получателей, даже если у них ранг 0
        known_ids = {int(s["user_id"]) for s in staff}
        for uid in active_ids:
            if uid not in known_ids:
                m = await db.get_member_with_user(chat_id, uid)
                staff.append({
                    "user_id": uid,
                    "rank_level": int(m.get("rank_level", 0)),
                    "nickname": m.get("nickname"),
                    "full_name": m.get("full_name") or f"ID {uid}",
                })

        rows = []
        for s in staff[:20]:
            suid = int(s["user_id"])
            mark = "✅" if suid in active_ids else "❌"
            label = (s.get("nickname") or s.get("full_name") or f"ID {suid}")[:22]
            rows.append([
                InlineKeyboardButton(
                    text=f"{mark} {label} [{s.get('rank_level', 0)}] ({suid})",
                    callback_data=f"adm:logdm:{chat_id}:tog:{suid}",
                )
            ])
        rows.append([InlineKeyboardButton(text="➕ Добавить по @username / ID", callback_data=f"adm:logdm:{chat_id}:add")])
        rows.append([InlineKeyboardButton(text="⬅️ Назад к логам", callback_data=f"adm:logs:{chat_id}")])

        await _safe_edit(
            callback,
            "👥 <b>Кому отправлять логи наказаний в ЛС?</b>\n\n"
            "Нажимайте на администраторов ниже, чтобы включить (✅) или отключить (❌) рассылку логов в личку:",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    # ----- Вкладка «🎄 Новый год» (автопоздравление 1 января в 00:00 МСК) -----
    if section == "ny":
        chat = await db.ensure_chat(chat_id)
        if len(parts) >= 4:
            op = parts[3]
            if op == "tog":
                cur_en = int(chat.get("new_year_enabled", 1))
                await db.update_chat_fields(chat_id, new_year_enabled=0 if cur_en else 1)
                await callback.answer(
                    "Автопоздравление отключено ❌" if cur_en else "Автопоздравление включено ✅"
                )
            elif op == "text":
                await state.set_state(AdminInputStates.set_ny_text)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    "✏️ <b>Новогодний текст поздравления</b>\n\n"
                    "Отправьте сюда новый текст поздравления для этой беседы (до 3500 символов).\n"
                    "Чтобы вернуть стандартный текст SchoolVips, отправьте слово <code>стандарт</code>.\n\n"
                    "<i>Для отмены нажмите кнопку ниже или напишите <code>!отмена</code>.</i>",
                    _cancel_kb(chat_id, f"adm:ny:{chat_id}"),
                )
                return
            elif op == "photo":
                await state.set_state(AdminInputStates.set_ny_photo)
                await state.update_data(adm_chat_id=chat_id)
                await _safe_edit(
                    callback,
                    "🖼 <b>Загрузка новогодней открытки</b>\n\n"
                    "Отправьте сюда картинку как <b>Фото</b> (не файлом), и бот сохранит её "
                    "в качестве новогодней открытки для этой беседы.\n\n"
                    "<i>Для отмены нажмите кнопку ниже или напишите <code>!отмена</code>.</i>",
                    _cancel_kb(chat_id, f"adm:ny:{chat_id}"),
                )
                return
            elif op == "rsttxt":
                await db.update_chat_fields(chat_id, new_year_text=None)
                await callback.answer("Восстановлен стандартный текст поздравления 🔄")
            elif op == "rstpic":
                await db.update_chat_fields(chat_id, new_year_photo_id=None)
                await callback.answer("Восстановлена стандартная открытка SchoolVips 🖼")
            elif op == "nopic":
                await db.update_chat_fields(chat_id, new_year_photo_id="none")
                await callback.answer("Открытка отключена (будет только текст) 🚫")
            elif op == "rstsent":
                await db.update_chat_fields(chat_id, new_year_last_sent_year=0)
                await callback.answer("Статус отправки сброшен — поздравление снова готово ♻️")
            elif op == "preview":
                ok, _ = await send_new_year_greeting(
                    bot,
                    db,
                    chat_id,
                    target_chat_id=callback.from_user.id,
                    mention_all=False,
                )
                if ok:
                    await callback.answer(
                        "👁 Предпросмотр открытки и текста отправлен вам в ЛС!",
                        show_alert=True,
                    )
                else:
                    await callback.answer(
                        "❌ Не удалось отправить в ЛС. Сначала напишите боту /start в личные сообщения!",
                        show_alert=True,
                    )
                return
            elif op == "sendconfirm":
                members_cnt = len(await db.list_all_chat_members(chat_id))
                confirm_kb = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text="🚀 Да, поздравить чат сейчас!",
                                callback_data=f"adm:ny:{chat_id}:sendnow",
                            )
                        ],
                        [InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"adm:ny:{chat_id}")],
                    ]
                )
                await _safe_edit(
                    callback,
                    f"🚀 <b>Подтверждение отправки</b>\n\n"
                    f"Отправить новогоднюю открытку и поздравление в беседу прямо сейчас "
                    f"с упоминанием всех участников (<b>{members_cnt}</b>)?\n\n"
                    f"<i>Если сейчас ещё 31 декабря, автоотправка в 00:00 МСК 1 января останется активной.</i>",
                    confirm_kb,
                )
                return
            elif op == "sendnow":
                await callback.answer("🎄 Отправляю поздравление в беседу...")
                now_m = datetime.now(MSK_TZ)
                ok, mentioned = await send_new_year_greeting(bot, db, chat_id, mention_all=True)
                if ok and now_m.month == 1 and now_m.day == 1:
                    await db.update_chat_fields(chat_id, new_year_last_sent_year=now_m.year)
                if ok:
                    text_ny, kb_ny = await _render_new_year_panel(db, chat_id)
                    await _safe_edit(
                        callback,
                        f"✅ <b>Поздравление отправлено в беседу!</b> (упомянуто: <b>{mentioned}</b>)\n\n{text_ny}",
                        kb_ny,
                    )
                    return

        text_ny, kb_ny = await _render_new_year_panel(db, chat_id)
        await _safe_edit(callback, text_ny, kb_ny)
        return

    # ----- Бэкап SQLite базы данных -----
    if section == "backup":
        tmp_path: Path | None = None
        try:
            # Сбрасываем WAL-журнал в основной файл БД, чтобы бэкап был 100% актуальным
            await db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            with tempfile.NamedTemporaryFile(prefix="schoolvips_backup_", suffix=".db", delete=False) as tf:
                tmp_path = Path(tf.name)
            shutil.copy2(db.db_path, tmp_path)
            doc = FSInputFile(str(tmp_path), filename=f"schoolvips_backup_{int(time.time())}.db")
            await bot.send_document(
                chat_id=callback.from_user.id,
                document=doc,
                caption=f"💾 Резервная копия базы данных <b>{esc(BOT_DISPLAY_NAME)}</b>.",
            )
            await callback.answer("✅ Резервная копия базы отправлена вам в ЛС!", show_alert=True)
        except TelegramAPIError:
            await callback.answer(
                "⚠️ Не удалось отправить файл в ЛС — сначала напишите боту /start в личных сообщениях!",
                show_alert=True,
            )
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return

    # ----- Восстановление SQLite базы данных из бэкапа -----
    if section == "restore":
        await state.set_state(AdminInputStates.restore_db)
        await state.update_data(adm_chat_id=chat_id)
        cancel_markup = (
            _cancel_kb(chat_id, f"adm:home:{chat_id}")
            if chat_id != 0
            else InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm:close:0")]]
            )
        )
        await _safe_edit(
            callback,
            "📥 <b>Восстановление базы данных из бэкапа</b>\n\n"
            "Отправьте сюда файл резервной копии (<code>schoolvips_backup_....db</code>), "
            "ранее сохранённый через кнопку <b>💾 Бэкап БД</b>.\n\n"
            "⚠️ <i>Текущая база будет заменена загруженной, а новые таблицы/колонки добавятся автоматически.</i>\n"
            "Для отмены нажмите кнопку ниже или напишите <code>!отмена</code>.",
            cancel_markup,
        )
        return


async def _render_new_year_panel(db: Database, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    """Отрисовать вкладку «🎄 Новый год» для конкретной беседы."""
    chat = await db.ensure_chat(chat_id)
    enabled = int(chat.get("new_year_enabled", 1)) == 1
    custom_txt = (chat.get("new_year_text") or "").strip()
    eff_text = custom_txt or DEFAULT_NEW_YEAR_TEXT
    photo_id = chat.get("new_year_photo_id")

    en_str = "✅ Вкл" if enabled else "❌ Выкл"
    if custom_txt:
        txt_str = f"✏️ Свой текст ({len(custom_txt)} симв.)"
    else:
        txt_str = f"🎨 Стандартный SchoolVips ({len(DEFAULT_NEW_YEAR_TEXT)} симв.)"

    if photo_id == "none":
        pic_str = "🚫 Без открытки (только текст)"
    elif isinstance(photo_id, str) and photo_id.strip():
        pic_str = "📸 Своя загруженная открытка"
    elif DEFAULT_NEW_YEAR_PHOTO_PATH.exists():
        pic_str = "🖼 Стандартная открытка SchoolVips 2027"
    else:
        pic_str = "⚠️ Файл стандартной открытки не найден"

    now_msk = datetime.now(MSK_TZ)
    target_year = now_msk.year if (now_msk.month == 1 and now_msk.day == 1) else now_msk.year + 1
    last_sent = int(chat.get("new_year_last_sent_year", 0))

    if now_msk.month == 1 and now_msk.day == 1:
        countdown = "🎆 Сегодня <b>1 января</b> (МСК)!"
    else:
        next_ny = datetime(target_year, 1, 1, 0, 0, 0, tzinfo=MSK_TZ)
        rem_sec = max(0, int((next_ny - now_msk).total_seconds()))
        countdown = f"⏳ До <b>01.01.{target_year} 00:00 МСК</b>: <b>{format_duration_ru(rem_sec, compact=True)}</b>"

    if last_sent >= target_year:
        sent_str = f"✅ Уже отправлено в <b>{last_sent}</b> году"
    else:
        sent_str = f"🕒 Ожидает отправки <b>01.01.{target_year} в 00:00 МСК</b>"

    snippet = esc(eff_text[:220]) + ("…" if len(eff_text) > 220 else "")
    title = esc(chat["title"] or f"Чат {chat_id}")

    text = (
        f"🎄 <b>Новый год — Настройка поздравления</b>\n"
        f"💬 Беседа: <b>{title}</b>\n\n"
        f"• 🔔 Автоотправка в 00:00 МСК 1 января: <b>{en_str}</b>\n"
        f"• {countdown}\n"
        f"• 📬 Статус: {sent_str}\n"
        f"• 📝 Текст: <b>{txt_str}</b>\n"
        f"• 🖼 Открытка: <b>{pic_str}</b>\n"
        f"• 📢 Упоминания: <b>все участники беседы</b>\n\n"
        f"<b>Начало текста:</b>\n"
        f"<blockquote>{snippet}</blockquote>"
    )

    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"🔔 Автоотправка 00:00 МСК: {en_str}",
                callback_data=f"adm:ny:{chat_id}:tog",
            )
        ],
        [
            InlineKeyboardButton(text="✏️ Изменить текст", callback_data=f"adm:ny:{chat_id}:text"),
            InlineKeyboardButton(text="🖼 Загрузить открытку", callback_data=f"adm:ny:{chat_id}:photo"),
        ],
        [
            InlineKeyboardButton(text="🔄 Стандарт. текст", callback_data=f"adm:ny:{chat_id}:rsttxt"),
            InlineKeyboardButton(text="🔄 Стандарт. открытка", callback_data=f"adm:ny:{chat_id}:rstpic"),
        ],
        [
            InlineKeyboardButton(text="👁 Предпросмотр (в ЛС)", callback_data=f"adm:ny:{chat_id}:preview"),
            InlineKeyboardButton(text="🚫 Без открытки", callback_data=f"adm:ny:{chat_id}:nopic"),
        ],
        [
            InlineKeyboardButton(text="🚀 Отправить в чат сейчас", callback_data=f"adm:ny:{chat_id}:sendconfirm"),
        ],
    ]
    if last_sent >= target_year:
        rows.append([
            InlineKeyboardButton(
                text="♻️ Сбросить статус «Отправлено»",
                callback_data=f"adm:ny:{chat_id}:rstsent",
            )
        ])
    rows.append([InlineKeyboardButton(text="🏠 В главное меню", callback_data=f"adm:home:{chat_id}")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _safe_edit(callback: CallbackQuery, text: str, kb: InlineKeyboardMarkup) -> None:
    if callback.message:
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass
    try:
        await callback.answer()
    except TelegramAPIError:
        pass


# ==============================================================================
# FSM-обработчики ввода значений владельцем
# ==============================================================================
async def _check_fsm_owner(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> tuple[int, dict] | None:
    data = await state.get_data()
    chat_id = data.get("adm_chat_id")
    if not chat_id or not message.from_user:
        await state.clear()
        return None
    if not await is_chat_owner(bot, db, config, int(chat_id), message.from_user.id):
        await state.clear()
        return None
    return int(chat_id), data


@router.message(AdminInputStates.find_user)
async def fsm_find_user(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    q = message.text.strip()
    uid: int | None = None
    if q.isdigit():
        uid = int(q)
    elif q.startswith("@"):
        user = await db.find_user_by_username(q)
        if user:
            uid = int(user["user_id"])
    else:
        user = await db.find_user_by_username(q)
        if user:
            uid = int(user["user_id"])

    if uid is None:
        await message.reply(
            "❌ Пользователь не найден в базе. Попробуйте указать его числовой Telegram ID или напишите <code>!отмена</code>."
        )
        return

    await state.clear()
    text, kb = await _render_user_card(bot, db, config, chat_id, uid)
    await message.reply(text, reply_markup=kb)


@router.message(AdminInputStates.set_user_xp)
async def fsm_set_user_xp(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, data = res
    if not message.text.strip().isdigit():
        await message.reply("❌ Введите целое неотрицательное число (или <code>!отмена</code>).")
        return
    uid = int(data["target_uid"])
    new_xp, new_lvl = await db.set_xp(chat_id, uid, int(message.text.strip()))
    await state.clear()
    text, kb = await _render_user_card(bot, db, config, chat_id, uid)
    await message.reply(f"✅ Опыт обновлён: <b>{new_xp} XP</b> (ур. <b>{new_lvl}</b>).\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_user_level)
async def fsm_set_user_level(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, data = res
    if not message.text.strip().isdigit() or int(message.text.strip()) < 1:
        await message.reply("❌ Введите целое число уровня ≥ 1 (или <code>!отмена</code>).")
        return
    uid = int(data["target_uid"])
    lvl = int(message.text.strip())
    new_xp, new_lvl = await db.set_xp(chat_id, uid, xp_for_level(lvl))
    await state.clear()
    text, kb = await _render_user_card(bot, db, config, chat_id, uid)
    await message.reply(f"✅ Установлен <b>{new_lvl} уровень</b> ({new_xp} XP).\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_user_balance)
async def fsm_set_user_balance(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, data = res
    if not message.text.strip().isdigit():
        await message.reply("❌ Введите целое неотрицательное число SV-коинов (или <code>!отмена</code>).")
        return
    uid = int(data["target_uid"])
    bal = await db.set_balance(chat_id, uid, int(message.text.strip()))
    await state.clear()
    text, kb = await _render_user_card(bot, db, config, chat_id, uid)
    await message.reply(f"✅ Баланс установлен: <b>{format_coins(bal)}</b>.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_marriage_days)
async def fsm_set_marriage_days(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, data = res
    if not message.text.strip().isdigit():
        await message.reply("❌ Введите целое число дней (или <code>!отмена</code>).")
        return
    uid = int(data["target_uid"])
    days = int(message.text.strip())
    new_ts = int(time.time()) - days * 86400
    await db.update_marriage_date(chat_id, uid, new_ts)
    tier = get_marriage_tier(days * 86400)
    await state.clear()
    text, kb = await _render_user_card(bot, db, config, chat_id, uid)
    await message.reply(
        f"✅ Стаж брака установлен на <b>{days} дн.</b> ({tier.emoji} {esc(tier.title)}).\n\n{text}",
        reply_markup=kb,
    )


@router.message(AdminInputStates.create_rank)
async def fsm_create_rank(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    parts = message.text.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[0].isdigit():
        await message.reply("❌ Укажите уровень и название через пробел, например: <code>5 Куратор JB</code>")
        return
    lvl = int(parts[0])
    if not (1 <= lvl <= 99):
        await message.reply("❌ Уровень должен быть от 1 до 99 (100 — строго Создатель).")
        return
    await db.upsert_rank(chat_id, lvl, parts[1].strip()[:40], emoji="⭐️")
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(
        f"✅ Ранг <b>[{lvl}] {esc(parts[1].strip()[:40])}</b> создан!\n\n{text}",
        reply_markup=kb,
    )


@router.message(AdminInputStates.rename_rank)
async def fsm_rename_rank(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, data = res
    lvl = int(data["rank_level"])
    new_name = message.text.strip()[:40]
    await db.rename_rank(chat_id, lvl, new_name)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Ранг уровня <code>{lvl}</code> переименован в <b>{esc(new_name)}</b>.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_rank_emoji)
async def fsm_set_rank_emoji(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, data = res
    lvl = int(data["rank_level"])
    new_emoji = message.text.strip()
    if not new_emoji or len(new_emoji) > 16:
        await message.reply("❌ Укажите 1–2 смайлика (до 16 символов) или напишите <code>!отмена</code>.")
        return
    ok = await db.update_rank_emoji(chat_id, lvl, new_emoji)
    await state.clear()
    rank = await db.get_rank(chat_id, lvl)
    r_name = esc(rank["name"]) if rank else f"Ранг {lvl}"
    text, kb = await _render_home(db, chat_id)
    if ok:
        await message.reply(
            f"✅ Значок ранга обновлён: {esc(new_emoji)} <b>{r_name}</b> [<code>{lvl}</code>].\n\n{text}",
            reply_markup=kb,
        )
    else:
        await message.reply(f"❌ Не удалось обновить значок ранга {lvl}.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_user_birthday)
async def fsm_set_user_birthday(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, data = res
    uid = int(data["target_uid"])
    parsed = parse_birthday_ddmm(message.text)
    if not parsed:
        await message.reply(
            "❌ Некорректная дата! Введите день и месяц в формате <code>ДД.ММ</code> (например: <code>15.05</code>) или <code>!отмена</code>."
        )
        return
    day, month = parsed
    await db.set_birthday(chat_id, uid, day, month)
    await state.clear()
    text, kb = await _render_user_card(bot, db, config, chat_id, uid)
    await message.reply(
        f"✅ День рождения участника <code>{uid}</code> обновлён: <b>{format_birthday_date(day, month)}</b>.\n\n{text}",
        reply_markup=kb,
    )


@router.message(AdminInputStates.set_welcome)
async def fsm_set_welcome(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    await db.update_chat_fields(chat_id, welcome_text=message.text.strip()[:3500], welcome_enabled=1)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Новое приветствие сохранено и включено!\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_rules)
async def fsm_set_rules(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    await db.update_chat_fields(chat_id, rules_text=message.text.strip()[:3500])
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Правила беседы обновлены!\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.add_server)
async def fsm_add_server(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text or not message.from_user:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if raw.lower().startswith("connect "):
        raw = raw[8:].strip()
    parsed = parse_server_address(raw)
    if not parsed:
        await message.reply("❌ Некорректный IP:PORT. Пример: <code>46.174.50.100:27015 [JB] SchoolVips</code>")
        return

    host, port = parsed
    tokens = raw.split(maxsplit=1)
    cname = tokens[1].strip() if len(tokens) > 1 else ""
    await db.add_server(chat_id, host, port, cname, message.from_user.id)
    st = await query_cs16_server(host, port, timeout=config.a2s_timeout)
    await state.clear()

    status_line = (
        f"🟢 Сервер онлайн: <b>{esc(st.info.name)}</b> ({st.info.players_count}/{st.info.max_players})"
        if (st.online and st.info)
        else "🔴 Сервер добавлен, но сейчас не ответил на A2S-запрос."
    )
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Сервер <code>{esc(host)}:{port}</code> сохранён!\n{status_line}\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_daily_xp)
async def fsm_set_daily_xp(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    if not message.text.strip().isdigit():
        await message.reply("❌ Введите целое число XP.")
        return
    val = int(message.text.strip())
    await db.update_chat_fields(chat_id, daily_xp=val)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Награда за <code>!награда</code> теперь: <b>+{val} XP</b>.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_daily_coins)
async def fsm_set_daily_coins(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    if not message.text.strip().isdigit():
        await message.reply("❌ Введите целое число SV-коинов.")
        return
    val = int(message.text.strip())
    await db.update_chat_fields(chat_id, daily_coins=val)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Бонус валюты за <code>!награда</code> теперь: <b>+{format_coins(val)}</b>.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_blackjack_cooldown)
async def fsm_set_blackjack_cooldown(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if not raw.isdigit() or not (0 <= int(raw) <= 86400):
        await message.reply(
            "❌ Введите целое число секунд от <code>0</code> (без КД) до <code>86400</code> (24 часа), либо <code>!отмена</code>."
        )
        return
    val = int(raw)
    await db.update_chat_fields(chat_id, blackjack_cooldown=val)
    await state.clear()
    label = f"<b>{format_duration_ru(val)}</b> ({val} сек.)" if val > 0 else "<b>выключен (без КД)</b>"
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Кулдаун игры «Блэкджек / 21 очко» теперь: {label}.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_crocodile_cooldown)
async def fsm_set_crocodile_cooldown(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if not raw.isdigit() or not (0 <= int(raw) <= 86400):
        await message.reply(
            "❌ Введите целое число секунд от <code>0</code> (без КД) до <code>86400</code> (24 часа), либо <code>!отмена</code>."
        )
        return
    val = int(raw)
    await db.update_chat_fields(chat_id, crocodile_cooldown=val)
    await state.clear()
    label = f"<b>{format_duration_ru(val)}</b> ({val} сек.)" if val > 0 else "<b>выключен (без КД)</b>"
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Кулдаун игры «Крокодил» теперь: {label}.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_mines_cooldown)
async def fsm_set_mines_cooldown(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if not raw.isdigit() or not (0 <= int(raw) <= 86400):
        await message.reply(
            "❌ Введите целое число секунд от <code>0</code> (без КД) до <code>86400</code> (24 часа), либо <code>!отмена</code>."
        )
        return
    val = int(raw)
    await db.update_chat_fields(chat_id, mines_cooldown=val)
    await state.clear()
    label = f"<b>{format_duration_ru(val)}</b> ({val} сек.)" if val > 0 else "<b>выключен (без КД)</b>"
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Кулдаун игры «Сапёр» теперь: {label}.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_rr_cooldown)
async def fsm_set_rr_cooldown(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if not raw.isdigit() or not (0 <= int(raw) <= 86400):
        await message.reply(
            "❌ Введите целое число секунд от <code>0</code> (без КД) до <code>86400</code> (24 часа), либо <code>!отмена</code>."
        )
        return
    val = int(raw)
    await db.update_chat_fields(chat_id, russian_roulette_cooldown=val)
    await state.clear()
    label = f"<b>{format_duration_ru(val)}</b> ({val} сек.)" if val > 0 else "<b>выключен (без КД)</b>"
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Кулдаун игры «Русская рулетка» теперь: {label}.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_riot_cooldown)
async def fsm_set_riot_cooldown(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if not raw.isdigit() or not (0 <= int(raw) <= 86400):
        await message.reply(
            "❌ Введите целое число секунд от <code>0</code> (без КД) до <code>86400</code> (24 часа), либо <code>!отмена</code>."
        )
        return
    val = int(raw)
    await db.update_chat_fields(chat_id, riot_cooldown=val)
    await state.clear()
    label = f"<b>{format_duration_ru(val)}</b> ({val} сек.)" if val > 0 else "<b>выключен (без КД)</b>"
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Общий КД ивента «Бунт на зоне» теперь: {label}.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_riot_reward)
async def fsm_set_riot_reward(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if not raw.isdigit() or not (0 <= int(raw) <= 100_000):
        await message.reply("❌ Введите целое число SV от <code>0</code> до <code>100000</code>, либо <code>!отмена</code>.")
        return
    val = int(raw)
    await db.update_chat_fields(chat_id, riot_reward=val)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(
        f"✅ Награда за победу в «Бунте на зоне» теперь: <b>{format_coins(val)}</b> каждому участнику.\n\n{text}",
        reply_markup=kb,
    )


@router.message(AdminInputStates.set_ad_whitelist)
async def fsm_set_ad_whitelist(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    new_val = "" if raw in ("-", "очистить", "clear") else raw[:500]
    await db.update_chat_fields(chat_id, anti_ad_whitelist=new_val)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    msg_info = "Белый список ссылок очищен." if not new_val else f"Белый список ссылок обновлён: <code>{esc(new_val)}</code>"
    await message.reply(f"✅ {msg_info}\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.add_stopwords)
async def fsm_add_stopwords(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text or not message.from_user:
        return
    chat_id, _ = res
    import re as _re

    words = [w.strip() for w in _re.split(r"[,;\n]+", message.text) if w.strip()]
    added = await db.add_stopwords(chat_id, words, message.from_user.id)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"✅ Добавлено новых стоп-слов: <b>{added}</b>.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.remove_stopword)
async def fsm_remove_stopword(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    import re as _re

    words = [w.strip() for w in _re.split(r"[,;\n]+", message.text) if w.strip()]
    removed = 0
    for w in words:
        if await db.remove_stopword(chat_id, w):
            removed += 1
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(f"🗑 Удалено стоп-слов из списка: <b>{removed}</b>.\n\n{text}", reply_markup=kb)


@router.message(AdminInputStates.set_log_chat)
async def fsm_set_log_chat(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if raw == "0":
        await db.update_chat_fields(chat_id, log_chat_id=None)
        await state.clear()
        text, kb = await _render_home(db, chat_id)
        await message.reply(f"✅ Лог-канал отключён.\n\n{text}", reply_markup=kb)
        return
    if not raw.lstrip("-").isdigit():
        await message.reply("❌ Укажите числовой ID канала/чата (например: <code>-1001234567890</code>) или <code>0</code>.")
        return
    target_log_id = int(raw)
    await db.update_chat_fields(chat_id, log_chat_id=target_log_id)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(
        f"✅ Лог-канал установлен: <code>{target_log_id}</code>!\n"
        f"<i>Убедитесь, что бот добавлен туда администратором.</i>\n\n{text}",
        reply_markup=kb,
    )


@router.message(AdminInputStates.add_log_recipient)
async def fsm_add_log_recipient(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    q = message.text.strip()
    uid: int | None = None
    if q.isdigit():
        uid = int(q)
    else:
        user = await db.find_user_by_username(q)
        if user:
            uid = int(user["user_id"])
    if uid is None:
        await message.reply("❌ Пользователь не найден в базе. Укажите числовой Telegram ID или напишите <code>!отмена</code>.")
        return
    await db.add_admin_log_recipient(chat_id, uid)
    await state.clear()
    text, kb = await _render_home(db, chat_id)
    await message.reply(
        f"✅ Пользователь <code>{uid}</code> добавлен в список получателей логов в ЛС!\n\n{text}",
        reply_markup=kb,
    )


@router.message(AdminInputStates.set_ny_text)
async def fsm_set_ny_text(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res or not message.text:
        return
    chat_id, _ = res
    raw = message.text.strip()
    if raw.lower() in ("!отмена", "отмена"):
        await state.clear()
        text_ny, kb_ny = await _render_new_year_panel(db, chat_id)
        await message.reply(f"Отменено.\n\n{text_ny}", reply_markup=kb_ny)
        return
    if raw.lower() in ("стандарт", "сброс", "default"):
        await db.update_chat_fields(chat_id, new_year_text=None)
        await state.clear()
        text_ny, kb_ny = await _render_new_year_panel(db, chat_id)
        await message.reply(f"🔄 Восстановлен стандартный новогодний текст!\n\n{text_ny}", reply_markup=kb_ny)
        return
    if len(raw) > 3500:
        await message.reply(
            f"❌ Текст слишком длинный ({len(raw)} симв.). Максимум — <b>3500</b> символов. Сократите и отправьте снова:"
        )
        return
    await db.update_chat_fields(chat_id, new_year_text=raw)
    await state.clear()
    text_ny, kb_ny = await _render_new_year_panel(db, chat_id)
    await message.reply(f"✅ Новогодний текст поздравления сохранён!\n\n{text_ny}", reply_markup=kb_ny)


@router.message(AdminInputStates.set_ny_photo)
async def fsm_set_ny_photo(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    res = await _check_fsm_owner(message, state, bot, db, config)
    if not res:
        return
    chat_id, _ = res
    if message.text and message.text.strip().lower() in ("!отмена", "отмена"):
        await state.clear()
        text_ny, kb_ny = await _render_new_year_panel(db, chat_id)
        await message.reply(f"Отменено.\n\n{text_ny}", reply_markup=kb_ny)
        return
    if not message.photo:
        await message.reply(
            "❌ Пожалуйста, отправьте картинку именно как <b>Фото</b> (со сжатием, не файлом), "
            "либо напишите <code>!отмена</code>."
        )
        return
    file_id = message.photo[-1].file_id
    await db.update_chat_fields(chat_id, new_year_photo_id=file_id)
    await state.clear()
    text_ny, kb_ny = await _render_new_year_panel(db, chat_id)
    await message.reply(f"✅ Новогодняя открытка для этой беседы сохранена!\n\n{text_ny}", reply_markup=kb_ny)


@router.message(AdminInputStates.restore_db)
async def fsm_restore_db(
    message: Message, state: FSMContext, bot: Bot, db: Database, config: Config
) -> None:
    """Принять файл .db от владельца и безопасно восстановить SQLite-базу с автомиграцией."""
    if not message.from_user:
        await state.clear()
        return
    data = await state.get_data()
    chat_id = int(data.get("adm_chat_id", 0))

    # Проверяем права владельца (для chat_id == 0 — глобальный OWNER_IDS)
    allowed = (
        message.from_user.id in config.owner_ids
        if chat_id == 0
        else await is_chat_owner(bot, db, config, chat_id, message.from_user.id)
    )
    if not allowed:
        await state.clear()
        return

    if not message.document:
        await message.reply(
            "❌ Пожалуйста, отправьте именно <b>файл</b> базы данных (<code>.db</code>) "
            "или напишите <code>!отмена</code>."
        )
        return

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="schoolvips_restore_", suffix=".db", delete=False) as tf:
            tmp_path = Path(tf.name)
        await bot.download(message.document, destination=tmp_path)

        # Проверяем сигнатуру файла SQLite 3
        with open(tmp_path, "rb") as f:
            header = f.read(16)
        if header != b"SQLite format 3\x00":
            await message.reply(
                "❌ Этот файл не является базой данных SQLite! Отправьте правильный файл <code>.db</code>."
            )
            return

        await db.close()
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(db.db_path) + suffix)
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass
        shutil.copy2(tmp_path, db.db_path)
        await db.connect()  # Автоматически применит все миграции (например, колонку nickname!)
        await state.clear()

        await message.reply(
            "✅ <b>База данных успешно восстановлена!</b>\n"
            "Все участники, опыт, баланс, ранги, браки, питомцы и серверы на месте.\n\n"
            "Открыть панель: <code>/admin</code> или <code>!панель</code>"
        )
    except Exception as exc:
        try:
            await db.connect()
        except Exception:
            pass
        await message.reply(f"❌ Ошибка при восстановлении базы: <code>{esc(str(exc))}</code>")
    finally:
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
