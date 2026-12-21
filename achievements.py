"""Система достижений (Ачивки): автоматическая проверка, награды SV/XP и просмотр (!ачивки)."""

from __future__ import annotations

from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.types import Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import ACHIEVEMENTS, CASE_SKINS_BY_ID, AchievementInfo
from utils.formatting import MSK_TZ, esc, format_coins, progress_bar, user_mention

router = Router(name="achievements")


async def evaluate_and_unlock_achievements(
    db: Database,
    chat_id: int,
    user_id: int,
    *,
    current_hour_msk: int | None = None,
) -> list[AchievementInfo]:
    """
    Проверить все достижения участника и атомарно разблокировать newly-earned ачивки.
    Возвращает список ТОЛЬКО ЧТО открытых достижений (награды начисляются строго 1 раз!).
    """
    member = await db.ensure_member(chat_id, user_id)
    existing_rows = await db.list_user_achievements(chat_id, user_id)
    owned = {str(r["ach_id"]) for r in existing_rows}

    to_unlock: list[str] = []

    msgs = int(member.get("messages_total") or 0)
    if "first_steps" not in owned and msgs >= 10:
        to_unlock.append("first_steps")
    if "chatterbox" not in owned and msgs >= 250:
        to_unlock.append("chatterbox")
    if "veteran" not in owned and msgs >= 1000:
        to_unlock.append("veteran")

    if "night_owl" not in owned and current_hour_msk is not None and 0 <= current_hour_msk < 5:
        to_unlock.append("night_owl")

    if "rich_sv" not in owned and int(member.get("balance") or 0) >= 5000:
        to_unlock.append("rich_sv")

    if "rep_hero" not in owned and int(member.get("reputation") or 0) >= 10:
        to_unlock.append("rep_hero")

    if "clan_member" not in owned:
        if await db.get_user_clan(chat_id, user_id):
            to_unlock.append("clan_member")

    if "business_owner" not in owned:
        if await db.get_business(chat_id, user_id):
            to_unlock.append("business_owner")

    if "knife_owner" not in owned:
        inv = await db.get_user_inventory(chat_id, user_id)
        for item in inv:
            sk = CASE_SKINS_BY_ID.get(str(item["skin_id"]))
            if sk and sk.rarity == "knife":
                to_unlock.append("knife_owner")
                break

    if "family_person" not in owned:
        if await db.get_marriage(chat_id, user_id):
            to_unlock.append("family_person")

    if "pet_lover" not in owned:
        if await db.get_pet(chat_id, user_id):
            to_unlock.append("pet_lover")

    if "gift_star" not in owned:
        if await db.count_user_gifts(chat_id, user_id) >= 3:
            to_unlock.append("gift_star")

    newly_unlocked: list[AchievementInfo] = []
    for ach_id in to_unlock:
        info = ACHIEVEMENTS.get(ach_id)
        if not info:
            continue
        inserted = await db.unlock_achievement(chat_id, user_id, ach_id)
        if inserted:
            if info.reward_sv > 0:
                await db.add_balance(chat_id, user_id, info.reward_sv)
            if info.reward_xp > 0:
                await db.add_xp(chat_id, user_id, info.reward_xp)
            newly_unlocked.append(info)

    return newly_unlocked


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ачивки", "достижения", "мои ачивки", "награды профиль"),
)
async def cmd_achievements(
    message: Message, cmd_args: str, bot: Bot, db: Database
) -> None:
    """!ачивки [@user] — показать открытые и доступные достижения участника."""
    if not message.from_user:
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name
    is_self = uid == message.from_user.id

    hour_msk = datetime.now(MSK_TZ).hour if is_self else None
    newly = await evaluate_and_unlock_achievements(
        db, message.chat.id, uid, current_hour_msk=hour_msk
    )

    owned_rows = await db.list_user_achievements(message.chat.id, uid)
    owned_ids = {str(r["ach_id"]) for r in owned_rows}
    total_cnt = len(ACHIEVEMENTS)
    owned_cnt = sum(1 for k in ACHIEVEMENTS if k in owned_ids)
    bar = progress_bar(owned_cnt, total_cnt, length=10)

    lines = [
        f"🏅 <b>Достижения — {user_mention(uid, uname)}</b>",
        f"Прогресс: <code>[{bar}]</code> <b>{owned_cnt}/{total_cnt}</b>\n",
    ]

    if newly:
        total_sv = sum(a.reward_sv for a in newly)
        total_xp = sum(a.reward_xp for a in newly)
        badges = ", ".join(f"{a.emoji} <b>{esc(a.title)}</b>" for a in newly)
        lines.append(
            f"🎉 <b>Новые достижения открыты!</b>\n"
            f"{badges}\n"
            f"💰 Награда зачислена: <b>+{format_coins(total_sv)}</b> и <b>+{total_xp} XP</b>!\n"
        )

    unlocked_lines: list[str] = []
    locked_lines: list[str] = []
    for ach_id, info in ACHIEVEMENTS.items():
        if ach_id in owned_ids:
            unlocked_lines.append(f"• {info.emoji} <b>{esc(info.title)}</b> — <i>{esc(info.description)}</i>")
        else:
            locked_lines.append(
                f"• 🔒 <b>{esc(info.title)}</b> — {esc(info.description)} "
                f"(<i>+{info.reward_sv} SV, +{info.reward_xp} XP</i>)"
            )

    if unlocked_lines:
        lines.append("✅ <b>Получено:</b>")
        lines.extend(unlocked_lines)
        lines.append("")

    if locked_lines:
        lines.append("🎯 <b>Ещё можно открыть:</b>")
        lines.extend(locked_lines)

    await message.reply("\n".join(lines))
