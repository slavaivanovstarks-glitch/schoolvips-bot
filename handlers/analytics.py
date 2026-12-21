"""Отчёт по работе администрации (!отчёт админов) и график активности чата (!аналитика)."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from services.permissions import has_permission
from utils.command_filter import PrefixCommand
from utils.formatting import esc, format_datetime

router = Router(name="analytics")


def _parse_days(raw: str, default: int = 7) -> int:
    tok = (raw or "").strip().split()
    if tok and tok[0].isdigit():
        return max(1, min(90, int(tok[0])))
    return default


def _render_admin_report(
    report: list[dict], days: int, chat_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    lines = [f"📊 <b>Отчёт по работе администрации SchoolVips ({days} дн.)</b>\n"]
    if not report:
        lines.append("<i>В беседе пока не назначена администрация.</i>")
    else:
        total_all_actions = sum(int(r["total_actions"]) for r in report)
        lines.append(f"⚖️ Всего действий модерации за период: <b>{total_all_actions}</b>\n")

        for idx, r in enumerate(report[:20], start=1):
            nick = (r.get("nickname") or "").strip()
            full = (r.get("full_name") or f"ID {r['user_id']}").strip()
            name_str = f"{nick} ({full})" if nick and nick.lower() != full.lower() else (nick or full)
            seen = format_datetime(int(r["last_seen_at"])) if r.get("last_seen_at") else "нет данных"
            lines.append(
                f"<b>{idx}.</b> {esc(r['rank_emoji'])} <b>{esc(name_str)}</b> "
                f"<i>[{esc(r['rank_name'])}]</i>\n"
                f"   └ ⚖️ Действий: <b>{r['total_actions']}</b> "
                f"(🔇 {r['mutes']} • ⚠️ {r['warns']} • 👢 {r['kicks']} • 🔨 {r['bans']} • 🔓 {r['unactions']})\n"
                f"   └ 💬 Сообщений сегодня: <b>{r['messages_today']}</b> (всего: {r['messages_total']}) • 🕒 {seen}"
            )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=("• 📅 7 дней" if days == 7 else "📅 7 дней"),
                    callback_data=f"anl:adm:{chat_id}:7",
                ),
                InlineKeyboardButton(
                    text=("• 📆 30 дней" if days == 30 else "📆 30 дней"),
                    callback_data=f"anl:adm:{chat_id}:30",
                ),
            ]
        ]
    )
    return "\n".join(lines), kb


def _render_activity_chart(
    data: dict, chat_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    days = int(data["days"])
    by_hour: dict[int, int] = data["by_hour"]
    total_msgs = int(data["total_messages"])
    total_joins = int(data["total_joins"])
    active_members = int(data["active_members"])
    total_members = int(data["total_members"])

    # Суммируем по 2-часовым интервалам (МСК) для чистого графика на мобильном экране
    buckets: list[tuple[str, int]] = []
    for h in range(0, 24, 2):
        val = int(by_hour.get(h, 0)) + int(by_hour.get(h + 1, 0))
        buckets.append((f"{h:02d}–{h + 2:02d}", val))

    max_bucket = max((v for _, v in buckets), default=0)
    bar_width = 12
    chart_lines: list[str] = []
    for label, val in buckets:
        filled = int(round((val / max_bucket) * bar_width)) if max_bucket > 0 else 0
        bar = "█" * filled + "░" * (bar_width - filled)
        chart_lines.append(f"{label} │{bar}│ {val}")

    peak_h = max(by_hour, key=lambda h: by_hour[h]) if by_hour else 0
    peak_val = by_hour.get(peak_h, 0)
    peak_str = (
        f"<b>{peak_h:02d}:00–{peak_h:02d}:59 МСК</b> ({peak_val} сообщ.)"
        if peak_val > 0
        else "<i>пока нет данных</i>"
    )

    chart_body = "\n".join(chart_lines)
    text = (
        f"📈 <b>График активности чата SchoolVips ({days} дн., время МСК)</b>\n\n"
        f"💬 Сообщений за период: <b>{total_msgs:,}</b>\n"
        f"👋 Новых входов: <b>{total_joins}</b>\n"
        f"👥 Активных участников: <b>{active_members}</b> из <b>{total_members}</b>\n"
        f"🔥 Пик активности: {peak_str}\n\n"
        f"<pre>{chart_body}</pre>"
    ).replace(",", " ")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=("• 📅 7 дней" if days == 7 else "📅 7 дней"),
                    callback_data=f"anl:act:{chat_id}:7",
                ),
                InlineKeyboardButton(
                    text=("• 📆 30 дней" if days == 30 else "📆 30 дней"),
                    callback_data=f"anl:act:{chat_id}:30",
                ),
            ]
        ]
    )
    return text, kb


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("отчёт админов", "отчет админов", "работа админов", "стата админов"),
)
async def cmd_admin_report(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!отчёт админов [7|30] — подробный отчёт по работе администрации беседы."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_analytics"
    ):
        await message.reply("❌ У вашего ранга нет доступа к отчёту администрации и аналитике чата.")
        return

    days = _parse_days(cmd_args, default=7)
    report = await db.get_admin_activity_report(
        message.chat.id, days=days, owner_ids=config.owner_ids
    )
    text, kb = _render_admin_report(report, days, message.chat.id)
    await message.reply(text, reply_markup=kb)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("аналитика", "график", "активность чата", "статистика чата"),
)
async def cmd_chat_analytics(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!аналитика [7|30] — график активности беседы по часам (МСК)."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_analytics"
    ):
        await message.reply("❌ У вашего ранга нет доступа к аналитике и графикам чата.")
        return

    days = _parse_days(cmd_args, default=7)
    data = await db.get_hourly_activity(message.chat.id, days=days)
    text, kb = _render_activity_chart(data, message.chat.id)
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("anl:"))
async def cb_analytics_switch(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        return

    kind = parts[1]
    chat_id = int(parts[2])
    days = int(parts[3])

    if not await has_permission(bot, db, config, chat_id, callback.from_user.id, "can_analytics"):
        await callback.answer("❌ У вашего ранга нет доступа к аналитике.", show_alert=True)
        return

    if kind == "adm":
        report = await db.get_admin_activity_report(chat_id, days=days, owner_ids=config.owner_ids)
        text, kb = _render_admin_report(report, days, chat_id)
    elif kind == "act":
        data = await db.get_hourly_activity(chat_id, days=days)
        text, kb = _render_activity_chart(data, chat_id)
    else:
        return

    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer(f"Показан период: {days} дн.")
