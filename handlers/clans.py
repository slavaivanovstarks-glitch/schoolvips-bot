"""Система кланов SchoolVips (!клан, !создать клан, !топ кланов) с казной, прокачкой, иерархией и анти-дюпом."""

from __future__ import annotations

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
    CLAN_CREATE_COST,
    CLAN_LEAVE_COOLDOWN,
    CLAN_MAX_LEVEL,
    CLAN_ROLES,
    get_clan_farm_bonus_pct,
    get_clan_max_members,
    get_clan_upgrade_cost,
)
from utils.formatting import esc, format_coins, format_duration_ru, user_mention

router = Router(name="clans")

CLAN_INVITE_TTL = 300


@dataclass
class ClanInvite:
    invite_id: str
    chat_id: int
    clan_id: int
    clan_name: str
    inviter_id: int
    target_id: int
    created_at: float


_CLAN_INVITES: dict[str, ClanInvite] = {}


def _cleanup_invites() -> None:
    now = time.monotonic()
    stale = [k for k, v in _CLAN_INVITES.items() if now - v.created_at > CLAN_INVITE_TTL]
    for k in stale:
        _CLAN_INVITES.pop(k, None)


def _role_rank(role: str) -> int:
    return CLAN_ROLES.get(role, ("👤", "Участник", 1))[2]


def _role_label(role: str) -> str:
    em, title, _ = CLAN_ROLES.get(role, ("👤", "Участник", 1))
    return f"{em} {title}"


async def _check_leave_cooldown(db: Database, chat_id: int, user_id: int) -> int:
    """Анти-абуз: 24 часа после выхода/исключения/роспуска до вступления или создания нового клана."""
    m = await db.ensure_member(chat_id, user_id)
    last_left = int(m.get("last_clan_left_at", 0))
    if last_left <= 0:
        return 0
    rem = CLAN_LEAVE_COOLDOWN - (int(time.time()) - last_left)
    return max(0, rem)


async def _render_clan_card(db: Database, clan_id: int, viewer_id: int) -> tuple[str, InlineKeyboardMarkup]:
    clan = await db.get_clan_by_id(clan_id)
    if not clan:
        return "ℹ️ Клан не найден.", InlineKeyboardMarkup(inline_keyboard=[])

    members = await db.get_clan_members(clan_id)
    lvl = int(clan["level"])
    max_mem = get_clan_max_members(lvl)
    bonus_pct = get_clan_farm_bonus_pct(lvl)
    tag_str = f"[{esc(clan['tag'])}] " if clan.get("tag") else ""
    desc_line = f"📝 <i>{esc(clan['description'])}</i>\n" if clan.get("description") else ""

    viewer_role = "none"
    leader_name = "Неизвестно"
    for m in members:
        if int(m["user_id"]) == int(clan["leader_id"]):
            leader_name = m["full_name"] or f"ID {m['user_id']}"
        if int(m["user_id"]) == viewer_id:
            viewer_role = str(m["role"])

    if lvl < CLAN_MAX_LEVEL:
        up_cost = get_clan_upgrade_cost(lvl)
        up_line = f"⬆️ До {lvl + 1} ур.: <b>{format_coins(up_cost)}</b> из казны"
    else:
        up_cost = 0
        up_line = "🏆 Достигнут максимальный <b>10 уровень</b>!"

    text = (
        f"🏴 <b>Клан {tag_str}{esc(clan['name'])}</b>\n"
        f"{desc_line}\n"
        f"👑 Глава: <b>{esc(leader_name)}</b>\n"
        f"⭐ Уровень: <b>{lvl}/{CLAN_MAX_LEVEL}</b> • 🌾 Бонус к <code>!ферма</code>: <b>+{bonus_pct}%</b>\n"
        f"👥 Участников: <b>{len(members)}/{max_mem}</b>\n"
        f"🏦 Казна клана: <b>{format_coins(clan['treasury'])}</b> <i>(всего вложено: {format_coins(clan['total_donated'])})</i>\n"
        f"{up_line}\n\n"
        f"💡 <b>Команды клана:</b>\n"
        f"• <code>!клан вложить &lt;сумма&gt;</code> — пополнить казну <i>(без возврата!)</i>\n"
        f"• <code>!клан состав</code> — участники и иерархия\n"
        f"• <code>!клан пригласить @user</code> • <code>!клан кик @user</code> <i>(Офицер+)</i>\n"
        f"• <code>!клан повысить @user</code> / <code>!клан понизить @user</code> <i>(Глава)</i>\n"
        f"• <code>!клан тег &lt;тег&gt;</code> • <code>!клан описание &lt;текст&gt;</code> • <code>!клан передать @user</code> <i>(Глава)</i>"
    )

    rows: list[list[InlineKeyboardButton]] = []
    if viewer_role in ("officer", "leader") and lvl < CLAN_MAX_LEVEL:
        rows.append([
            InlineKeyboardButton(
                text=f"⬆️ Улучшить клан до {lvl + 1} ур. ({format_coins(up_cost)})",
                callback_data=f"cln:up:{clan_id}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="👥 Состав клана", callback_data=f"cln:mem:{clan_id}"),
        InlineKeyboardButton(text="🏆 Топ кланов", callback_data=f"cln:top:{clan['chat_id']}"),
    ])
    if viewer_role == "leader":
        rows.append([InlineKeyboardButton(text="💥 Распустить клан", callback_data=f"cln:dis1:{clan_id}")])
    elif viewer_role in ("member", "officer"):
        rows.append([InlineKeyboardButton(text="🚪 Покинуть клан", callback_data=f"cln:lv1:{clan_id}")])

    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_top_clans(db: Database, chat_id: int) -> str:
    top = await db.get_top_clans(chat_id, limit=10)
    if not top:
        return (
            "🏆 <b>Топ кланов SchoolVips</b>\n\n"
            "<i>В беседе пока нет ни одного клана.</i>\n"
            f"Создайте первый: <code>!создать клан &lt;название&gt;</code> ({format_coins(CLAN_CREATE_COST)})"
        )
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🏆 <b>Топ кланов беседы SchoolVips</b>\n"]
    for idx, c in enumerate(top, start=1):
        badge = medals.get(idx, f"<b>{idx}.</b>")
        tag = f"[{esc(c['tag'])}] " if c.get("tag") else ""
        leader = esc(c["leader_name"] or f"ID {c['leader_id']}")
        max_m = get_clan_max_members(int(c["level"]))
        lines.append(
            f"{badge} 🏴 <b>{tag}{esc(c['name'])}</b> — ур. <b>{c['level']}</b> • "
            f"🏦 {format_coins(c['treasury'])} • 👥 {c['members_count']}/{max_m}\n"
            f"     👑 Глава: {leader}"
        )
    return "\n".join(lines)


# ==============================================================================
# Топ кланов и создание клана
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("топ кланов", "кланы", "список кланов"),
)
async def cmd_top_clans(message: Message, db: Database) -> None:
    text = await _render_top_clans(db, message.chat.id)
    await message.reply(text)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("создать клан", "клан создать"),
)
async def cmd_create_clan(message: Message, cmd_args: str, db: Database) -> None:
    """Создать свой клан за 2 500 SV (!создать клан <название>)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    name = cmd_args.strip().strip("\"'«»").strip()
    if not name or len(name) < 2 or len(name) > 28 or "\n" in name:
        await message.reply(
            f"🏴 <b>Создание клана SchoolVips</b>\n\n"
            f"<b>Использование:</b> <code>!создать клан &lt;название от 2 до 28 симв.&gt;</code>\n"
            f"💰 Стоимость: <b>{format_coins(CLAN_CREATE_COST)}</b>"
        )
        return

    rem = await _check_leave_cooldown(db, message.chat.id, message.from_user.id)
    if rem > 0:
        await message.reply(
            f"⏳ После выхода из прошлого клана нужно подождать <b>{format_duration_ru(rem)}</b>."
        )
        return

    clan, err = await db.create_clan_atomic(
        message.chat.id, message.from_user.id, name=name, tag="", cost=CLAN_CREATE_COST
    )
    if err == "already_in_clan":
        await message.reply("❌ Вы уже состоите в клане! Сначала покиньте текущий (<code>!клан выйти</code>).")
        return
    if err == "name_taken":
        await message.reply("❌ Клан с таким названием уже существует в этой беседе.")
        return
    if err == "insufficient_funds":
        m = await db.ensure_member(message.chat.id, message.from_user.id)
        await message.reply(
            f"❌ Для создания клана нужно <b>{format_coins(CLAN_CREATE_COST)}</b>! "
            f"Ваш баланс: <b>{format_coins(m['balance'])}</b>."
        )
        return
    if not clan:
        await message.reply("❌ Не удалось создать клан. Попробуйте снова.")
        return

    text, kb = await _render_clan_card(db, int(clan["id"]), message.from_user.id)
    await message.reply(
        f"🎉 {user_mention(message.from_user.id, message.from_user.full_name)} основал(а) новый клан "
        f"за <b>{format_coins(CLAN_CREATE_COST)}</b>!\n\n{text}",
        reply_markup=kb,
    )


# ==============================================================================
# Подкоманды клана: вложить, улучшить, состав, пригласить, кик, повысить, понизить, передать, тег, описание, выйти, распустить
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан вложить", "клан казна", "клан пополнить"),
)
async def cmd_clan_deposit(message: Message, cmd_args: str, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan:
        await message.reply("❌ Вы не состоите в клане.")
        return

    token = cmd_args.strip().split()[0] if cmd_args.strip() else ""
    if not token.isdigit() or int(token) < 10:
        await message.reply(
            "🏦 <b>Взнос в казну клана:</b> <code>!клан вложить &lt;сумма от 10 SV&gt;</code>\n"
            "<i>⚠️ Средства в казне тратятся только на прокачку клана и обратно не выводятся.</i>"
        )
        return

    amount = int(token)
    ok, new_treasury = await db.deposit_clan_treasury_atomic(
        message.chat.id, int(clan["id"]), message.from_user.id, amount
    )
    if not ok:
        m = await db.ensure_member(message.chat.id, message.from_user.id)
        await message.reply(
            f"❌ Недостаточно SV-коинов! Ваш баланс: <b>{format_coins(m['balance'])}</b>."
        )
        return

    await message.reply(
        f"🏦 {user_mention(message.from_user.id, message.from_user.full_name)} вложил(а) "
        f"<b>+{format_coins(amount)}</b> в казну клана <b>«{esc(clan['name'])}»</b>!\n"
        f"💰 В казне теперь: <b>{format_coins(new_treasury)}</b>."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан улучшить", "клан прокачать", "клан ап"),
)
async def cmd_clan_upgrade(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan:
        await message.reply("❌ Вы не состоите в клане.")
        return
    if _role_rank(clan["my_role"]) < 2:
        await message.reply("❌ Прокачивать клан из казны могут только ⭐️ <b>Офицер</b> или 👑 <b>Глава</b>.")
        return

    lvl = int(clan["level"])
    if lvl >= CLAN_MAX_LEVEL:
        await message.reply("🏆 Ваш клан уже достиг максимального <b>10 уровня</b>!")
        return

    cost = get_clan_upgrade_cost(lvl)
    ok = await db.upgrade_clan_atomic(int(clan["id"]), lvl, cost)
    if not ok:
        await message.reply(
            f"❌ В казне недостаточно SV! Для {lvl + 1} уровня нужно <b>{format_coins(cost)}</b>, "
            f"сейчас в казне: <b>{format_coins(clan['treasury'])}</b>."
        )
        return

    new_lvl = lvl + 1
    await message.reply(
        f"🎉🏴 Клан <b>«{esc(clan['name'])}»</b> улучшен до <b>{new_lvl} уровня</b>!\n"
        f"👥 Лимит участников: <b>{get_clan_max_members(new_lvl)}</b>\n"
        f"🌾 Бонус к <code>!ферма</code>: <b>+{get_clan_farm_bonus_pct(new_lvl)}%</b>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан состав", "клан участники"),
)
async def cmd_clan_members(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan:
        await message.reply("❌ Вы не состоите в клане.")
        return
    members = await db.get_clan_members(int(clan["id"]))
    max_m = get_clan_max_members(int(clan["level"]))
    lines = [f"👥 <b>Состав клана «{esc(clan['name'])}» ({len(members)}/{max_m}):</b>\n"]
    for idx, m in enumerate(members, start=1):
        name = esc(m["full_name"] or f"ID {m['user_id']}")
        lines.append(
            f"{idx}. {_role_label(m['role'])} — <b>{name}</b> (вклад: {format_coins(m['donated'])})"
        )
    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан пригласить", "клан инвайт"),
)
async def cmd_clan_invite(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan:
        await message.reply("❌ Вы не состоите в клане.")
        return
    if _role_rank(clan["my_role"]) < 2:
        await message.reply("❌ Приглашать в клан могут только ⭐️ <b>Офицер</b> или 👑 <b>Глава</b>.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Ответьте на сообщение участника или укажите <code>@username</code>.")
        return
    if target.user_id == message.from_user.id or target.user_id == bot.id:
        await message.reply("❌ Пригласите другого участника беседы.")
        return
    if await db.get_user_clan(message.chat.id, target.user_id):
        await message.reply(f"❌ {user_mention(target.user_id, target.full_name)} уже состоит в клане.")
        return

    rem = await _check_leave_cooldown(db, message.chat.id, target.user_id)
    if rem > 0:
        await message.reply(
            f"⏳ У {user_mention(target.user_id, target.full_name)} действует КД после выхода из прошлого клана "
            f"(осталось <b>{format_duration_ru(rem, compact=True)}</b>)."
        )
        return

    cnt = await db.count_clan_members(int(clan["id"]))
    max_m = get_clan_max_members(int(clan["level"]))
    if cnt >= max_m:
        await message.reply(
            f"❌ В клане нет свободных мест ({cnt}/{max_m})! Прокачайте уровень клана через <code>!клан улучшить</code>."
        )
        return

    _cleanup_invites()
    inv_id = secrets.token_hex(4)
    _CLAN_INVITES[inv_id] = ClanInvite(
        invite_id=inv_id,
        chat_id=message.chat.id,
        clan_id=int(clan["id"]),
        clan_name=clan["name"],
        inviter_id=message.from_user.id,
        target_id=target.user_id,
        created_at=time.monotonic(),
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Вступить в клан", callback_data=f"cln:acc:{inv_id}"),
                InlineKeyboardButton(text="❌ Отказаться", callback_data=f"cln:dec:{inv_id}"),
            ]
        ]
    )
    await message.reply(
        f"🏴 {user_mention(target.user_id, target.full_name)}, вас приглашают в клан "
        f"<b>«{esc(clan['name'])}»</b> (ур. {clan['level']})!\n"
        f"Приглашение действительно 5 минут.",
        reply_markup=kb,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан повысить", "клан офицер"),
)
async def cmd_clan_promote(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan or clan["my_role"] != "leader":
        await message.reply("❌ Назначать офицеров может только 👑 <b>Глава клана</b>.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Укажите участника клана ответом или <code>@username</code>.")
        return
    t_clan = await db.get_user_clan(message.chat.id, target.user_id)
    if not t_clan or int(t_clan["id"]) != int(clan["id"]):
        await message.reply("❌ Этот пользователь не состоит в вашем клане.")
        return
    if t_clan["my_role"] != "member":
        await message.reply("ℹ️ Этот участник уже является офицером или главой клана.")
        return

    await db.set_clan_member_role(message.chat.id, int(clan["id"]), target.user_id, "officer")
    await message.reply(
        f"⭐️ {user_mention(target.user_id, target.full_name)} повышен(а) до роли <b>Офицер</b> в клане «{esc(clan['name'])}»!"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан понизить"),
)
async def cmd_clan_demote(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan or clan["my_role"] != "leader":
        await message.reply("❌ Понижать офицеров может только 👑 <b>Глава клана</b>.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Укажите офицера клана ответом или <code>@username</code>.")
        return
    t_clan = await db.get_user_clan(message.chat.id, target.user_id)
    if not t_clan or int(t_clan["id"]) != int(clan["id"]):
        await message.reply("❌ Этот пользователь не состоит в вашем клане.")
        return
    if t_clan["my_role"] != "officer":
        await message.reply("ℹ️ Понизить можно только участника с ролью ⭐️ Офицер.")
        return

    await db.set_clan_member_role(message.chat.id, int(clan["id"]), target.user_id, "member")
    await message.reply(
        f"👤 {user_mention(target.user_id, target.full_name)} понижен(а) до роли <b>Участник</b>."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан передать"),
)
async def cmd_clan_transfer_leader(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan or clan["my_role"] != "leader":
        await message.reply("❌ Передать лидерство может только 👑 <b>Глава клана</b>.")
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target or target.user_id == message.from_user.id:
        await message.reply("📝 Укажите другого участника вашего клана.")
        return
    ok = await db.transfer_clan_leadership(
        message.chat.id, int(clan["id"]), message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply("❌ Этот пользователь не состоит в вашем клане.")
        return
    await message.reply(
        f"👑 Новый <b>Глава клана «{esc(clan['name'])}»</b> — {user_mention(target.user_id, target.full_name)}!"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан кик", "клан исключить"),
)
async def cmd_clan_kick(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan or _role_rank(clan["my_role"]) < 2:
        await message.reply("❌ Исключать участников могут только ⭐️ <b>Офицер</b> или 👑 <b>Глава</b>.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Укажите участника клана ответом или <code>@username</code>.")
        return
    t_clan = await db.get_user_clan(message.chat.id, target.user_id)
    if not t_clan or int(t_clan["id"]) != int(clan["id"]):
        await message.reply("❌ Этот пользователь не состоит в вашем клане.")
        return
    if _role_rank(t_clan["my_role"]) >= _role_rank(clan["my_role"]):
        await message.reply("❌ Нельзя исключить участника с равной или более высокой ролью в клане.")
        return

    await db.remove_clan_member(message.chat.id, int(clan["id"]), target.user_id)
    await message.reply(
        f"🥾 {user_mention(target.user_id, target.full_name)} исключён(а) из клана <b>«{esc(clan['name'])}»</b>."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан тег"),
)
async def cmd_clan_tag(message: Message, cmd_args: str, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan or clan["my_role"] != "leader":
        await message.reply("❌ Менять тег клана может только 👑 <b>Глава клана</b>.")
        return
    tag = cmd_args.strip().strip("[]\"'").strip()
    if not tag or len(tag) > 6 or " " in tag:
        await message.reply("📝 Укажите короткий тег до 6 символов без пробелов, например: <code>!клан тег SV</code>")
        return
    await db.update_clan_meta(int(clan["id"]), tag=tag)
    await message.reply(f"✅ Тег клана обновлён: <b>[{esc(tag)}] {esc(clan['name'])}</b>")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан описание"),
)
async def cmd_clan_desc(message: Message, cmd_args: str, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan or clan["my_role"] != "leader":
        await message.reply("❌ Менять описание клана может только 👑 <b>Глава клана</b>.")
        return
    desc = cmd_args.strip()[:160]
    if not desc:
        await message.reply("📝 Укажите описание клана: <code>!клан описание Лучшие игроки JailBreak!</code>")
        return
    await db.update_clan_meta(int(clan["id"]), description=desc)
    await message.reply("✅ Описание клана обновлено!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан выйти", "покинуть клан"),
)
async def cmd_clan_leave(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan:
        await message.reply("ℹ️ Вы не состоите в клане.")
        return
    if clan["my_role"] == "leader":
        await message.reply(
            "👑 Глава не может просто выйти из клана! Сначала передайте лидерство "
            "(<code>!клан передать @user</code>) или распустите клан (<code>!клан распустить</code>)."
        )
        return
    await db.remove_clan_member(message.chat.id, int(clan["id"]), message.from_user.id)
    await message.reply(
        f"🚪 Вы покинули клан <b>«{esc(clan['name'])}»</b>.\n"
        f"<i>Вступить в новый клан можно через 24 часа.</i>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан распустить", "распустить клан"),
)
async def cmd_clan_disband(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    clan = await db.get_user_clan(message.chat.id, message.from_user.id)
    if not clan or clan["my_role"] != "leader":
        await message.reply("❌ Распустить клан может только 👑 <b>Глава клана</b>.")
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💥 Да, распустить навсегда", callback_data=f"cln:dis2:{clan['id']}"),
                InlineKeyboardButton(text="❌ Отмена", callback_data=f"cln:view:{clan['id']}"),
            ]
        ]
    )
    await message.reply(
        f"⚠️ Вы точно хотите распустить клан <b>«{esc(clan['name'])}»</b>?\n"
        f"<i>Казна ({format_coins(clan['treasury'])}) и уровень ({clan['level']}) сгорят безвозвратно!</i>",
        reply_markup=kb,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("клан", "мой клан"),
)
async def cmd_my_clan(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Показать карточку своего клана (или клана указанного участника)."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    clan = await db.get_user_clan(message.chat.id, uid)
    if not clan:
        if uid == message.from_user.id:
            await message.reply(
                f"🏴 Вы пока не состоите в клане.\n\n"
                f"• Создать свой клан: <code>!создать клан &lt;название&gt;</code> (<b>{format_coins(CLAN_CREATE_COST)}</b>)\n"
                f"• Посмотреть кланы беседы: <code>!топ кланов</code>"
            )
        else:
            await message.reply(f"ℹ️ {user_mention(uid, target.full_name if target else '')} не состоит в клане.")
        return

    text, kb = await _render_clan_card(db, int(clan["id"]), message.from_user.id)
    await message.reply(text, reply_markup=kb)


# ==============================================================================
# Интерактивные кнопки клана
# ==============================================================================
@router.callback_query(F.data.startswith("cln:"))
async def cb_clan(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, param = parts[1], parts[2]
    uid = callback.from_user.id

    # Принятие / отказ приглашения
    if action in ("acc", "dec"):
        _cleanup_invites()
        inv = _CLAN_INVITES.get(param)
        if not inv:
            await callback.answer("⌛ Приглашение устарело.", show_alert=True)
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except TelegramBadRequest:
                pass
            return
        if uid != inv.target_id:
            await callback.answer("❌ Это приглашение адресовано другому участнику.", show_alert=True)
            return
        _CLAN_INVITES.pop(param, None)
        if action == "dec":
            await callback.message.edit_text("🚫 Приглашение в клан отклонено.")
            await callback.answer("Вы отказались.")
            return

        clan = await db.get_clan_by_id(inv.clan_id)
        if not clan:
            await callback.message.edit_text("❌ Клан больше не существует.")
            await callback.answer()
            return
        if await db.get_user_clan(inv.chat_id, uid):
            await callback.answer("❌ Вы уже состоите в клане!", show_alert=True)
            return
        rem = await _check_leave_cooldown(db, inv.chat_id, uid)
        if rem > 0:
            await callback.answer(
                f"⏳ КД после выхода из прошлого клана: {format_duration_ru(rem, compact=True)}.",
                show_alert=True,
            )
            return
        cnt = await db.count_clan_members(inv.clan_id)
        if cnt >= get_clan_max_members(int(clan["level"])):
            await callback.answer("❌ В клане закончились места!", show_alert=True)
            return
        ok = await db.add_clan_member(inv.chat_id, inv.clan_id, uid)
        if not ok:
            await callback.answer("❌ Не удалось вступить в клан.", show_alert=True)
            return
        await callback.message.edit_text(
            f"🎉🏴 {user_mention(uid, callback.from_user.full_name)} вступил(а) в клан "
            f"<b>«{esc(clan['name'])}»</b>!"
        )
        await callback.answer("Добро пожаловать в клан!")
        return

    if action == "top":
        chat_id = int(param)
        text = await _render_top_clans(db, chat_id)
        try:
            await callback.message.edit_text(text)
        except TelegramBadRequest:
            pass
        await callback.answer()
        return

    clan_id = int(param)
    clan = await db.get_clan_by_id(clan_id)
    if not clan:
        await callback.answer("Клан не найден.", show_alert=True)
        return

    if action == "view":
        text, kb = await _render_clan_card(db, clan_id, uid)
        await callback.message.edit_text(text, reply_markup=kb)
        await callback.answer()
        return

    if action == "mem":
        members = await db.get_clan_members(clan_id)
        max_m = get_clan_max_members(int(clan["level"]))
        lines = [f"👥 <b>Состав клана «{esc(clan['name'])}» ({len(members)}/{max_m}):</b>\n"]
        for idx, m in enumerate(members, start=1):
            name = esc(m["full_name"] or f"ID {m['user_id']}")
            lines.append(
                f"{idx}. {_role_label(m['role'])} — <b>{name}</b> (вклад: {format_coins(m['donated'])})"
            )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к клану", callback_data=f"cln:view:{clan_id}")]]
        )
        await callback.message.edit_text("\n".join(lines), reply_markup=kb)
        await callback.answer()
        return

    my_clan = await db.get_user_clan(int(clan["chat_id"]), uid)
    if not my_clan or int(my_clan["id"]) != clan_id:
        await callback.answer("❌ Вы не участник этого клана!", show_alert=True)
        return

    if action == "up":
        if _role_rank(my_clan["my_role"]) < 2:
            await callback.answer("❌ Прокачивать клан могут только Офицер или Глава!", show_alert=True)
            return
        lvl = int(clan["level"])
        if lvl >= CLAN_MAX_LEVEL:
            await callback.answer("🏆 Максимальный уровень уже достигнут!", show_alert=True)
            return
        cost = get_clan_upgrade_cost(lvl)
        ok = await db.upgrade_clan_atomic(clan_id, lvl, cost)
        if not ok:
            await callback.answer(
                f"❌ В казне не хватает SV (нужно {format_coins(cost)}).",
                show_alert=True,
            )
            return
        text, kb = await _render_clan_card(db, clan_id, uid)
        await callback.message.edit_text(f"🎉 Клан улучшен до <b>{lvl + 1} уровня</b>!\n\n{text}", reply_markup=kb)
        await callback.answer(f"⬆️ Уровень клана: {lvl + 1}!")
        return

    if action == "lv1":
        if my_clan["my_role"] == "leader":
            await callback.answer("Глава не может просто выйти — передайте лидерство или распустите клан.", show_alert=True)
            return
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="🚪 Да, выйти", callback_data=f"cln:lv2:{clan_id}"),
                    InlineKeyboardButton(text="❌ Остаться", callback_data=f"cln:view:{clan_id}"),
                ]
            ]
        )
        await callback.message.edit_text(
            f"🚪 Вы уверены, что хотите покинуть клан <b>«{esc(clan['name'])}»</b>?\n"
            f"<i>Вступить в другой клан можно будет через 24 часа.</i>",
            reply_markup=kb,
        )
        await callback.answer()
        return

    if action == "lv2":
        if my_clan["my_role"] == "leader":
            await callback.answer("Глава не может выйти!", show_alert=True)
            return
        await db.remove_clan_member(int(clan["chat_id"]), clan_id, uid)
        await callback.message.edit_text(
            f"🚪 {user_mention(uid, callback.from_user.full_name)} покинул(а) клан <b>«{esc(clan['name'])}»</b>."
        )
        await callback.answer("Вы вышли из клана.")
        return

    if action == "dis1":
        if my_clan["my_role"] != "leader":
            await callback.answer("❌ Распустить клан может только Глава!", show_alert=True)
            return
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="💥 Да, распустить навсегда", callback_data=f"cln:dis2:{clan_id}"),
                    InlineKeyboardButton(text="❌ Отмена", callback_data=f"cln:view:{clan_id}"),
                ]
            ]
        )
        await callback.message.edit_text(
            f"⚠️ Точно распустить клан <b>«{esc(clan['name'])}»</b>?\n"
            f"<i>Казна ({format_coins(clan['treasury'])}) сгорит безвозвратно!</i>",
            reply_markup=kb,
        )
        await callback.answer()
        return

    if action == "dis2":
        if my_clan["my_role"] != "leader":
            await callback.answer("❌ Распустить клан может только Глава!", show_alert=True)
            return
        await db.disband_clan(int(clan["chat_id"]), clan_id)
        await callback.message.edit_text(
            f"💥 Клан <b>«{esc(clan['name'])}»</b> был распущен главой."
        )
        await callback.answer("Клан распущен.")
