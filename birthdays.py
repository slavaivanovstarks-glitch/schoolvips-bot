"""Календарь дней рождения: одноразовая установка !др ДД.ММ (редактирование — только владельцем в !панель) и !ближайшие др."""

from __future__ import annotations

import re
from datetime import date, datetime

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.types import Message

from database.db import Database
from utils.command_filter import PrefixCommand
from utils.formatting import MSK_TZ, esc

router = Router(name="birthdays")

_BDAY_RE = re.compile(r"^(\d{1,2})[.\-/](\d{1,2})(?:[.\-/]\d{2,4})?$")

_MONTH_NAMES_GEN = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


def parse_birthday_ddmm(raw: str) -> tuple[int, int] | None:
    """Распарсить дату рождения ДД.ММ (или ДД.ММ.ГГГГ) с проверкой календарной корректности."""
    m = _BDAY_RE.match((raw or "").strip())
    if not m:
        return None
    day = int(m.group(1))
    month = int(m.group(2))
    try:
        # 2024 — високосный год, поэтому 29.02 допустима
        datetime(2024, month, day)
    except ValueError:
        return None
    return day, month


def format_birthday_date(day: int, month: int) -> str:
    m_name = _MONTH_NAMES_GEN[month] if 1 <= month <= 12 else f"{month:02d}"
    return f"{day:02d}.{month:02d} ({day} {m_name})"


def days_until_birthday(day: int, month: int, today: date) -> int:
    """Количество дней до ближайшего дня рождения (0 = сегодня)."""
    year = today.year
    for y in (year, year + 1):
        try:
            cand = date(y, month, day)
        except ValueError:
            # 29 февраля в невисокосный год отмечаем 28 февраля
            cand = date(y, 2, 28)
        if cand >= today:
            return (cand - today).days
    return 365


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ближайшие др", "дни рождения", "календарь др", "др список"),
)
async def cmd_upcoming_birthdays(message: Message, db: Database) -> None:
    """!ближайшие др — список дней рождения участников беседы (без упоминаний)."""
    rows = await db.list_chat_birthdays(message.chat.id)
    if not rows:
        await message.reply(
            "🎂 <b>Календарь дней рождения SchoolVips пока пуст!</b>\n"
            "Укажите свою дату (одноразово): <code>!др ДД.ММ</code>, например <code>!др 15.05</code>."
        )
        return

    today = datetime.now(MSK_TZ).date()
    enriched: list[tuple[int, dict]] = []
    for r in rows:
        d = int(r["birth_day"])
        m = int(r["birth_month"])
        enriched.append((days_until_birthday(d, m, today), r))
    enriched.sort(key=lambda pair: (pair[0], (pair[1].get("full_name") or "").lower()))

    lines = ["🎂 <b>Календарь дней рождения беседы</b>\n"]
    for idx, (days_left, r) in enumerate(enriched[:25], start=1):
        d = int(r["birth_day"])
        m = int(r["birth_month"])
        nick = (r.get("nickname") or "").strip()
        full = (r.get("full_name") or f"ID {r['user_id']}").strip()
        label = f"{nick} ({full})" if nick and nick.lower() != full.lower() else (nick or full)
        if days_left == 0:
            when = "🎉 <b>СЕГОДНЯ!</b>"
        elif days_left == 1:
            when = "завтра"
        else:
            when = f"через {days_left} дн."
        lines.append(
            f"<code>{idx:>2}.</code> <b>{d:02d}.{m:02d}</b> — {esc(label)} <i>({when})</i>"
        )

    if len(enriched) > 25:
        lines.append(f"\n<i>...и ещё {len(enriched) - 25} участников</i>")
    lines.append("\n<i>Указать свой день рождения (один раз): <code>!др ДД.ММ</code></i>")
    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("др", "мой др", "день рождения"),
)
async def cmd_set_birthday(message: Message, cmd_args: str, db: Database) -> None:
    """!др <ДД.ММ> — одноразовая установка даты дня рождения участником."""
    if not message.from_user:
        return

    uid = message.from_user.id
    chat_id = message.chat.id
    member = await db.ensure_member(chat_id, uid)
    arg = cmd_args.strip()

    if arg.lower() in ("список", "календарь", "ближайшие", "все"):
        await cmd_upcoming_birthdays(message, db)
        return

    existing_day = member.get("birth_day")
    existing_month = member.get("birth_month")

    if not arg:
        if existing_day is not None and existing_month is not None:
            today = datetime.now(MSK_TZ).date()
            left = days_until_birthday(int(existing_day), int(existing_month), today)
            left_str = "🎉 Сегодня ваш день!" if left == 0 else f"через <b>{left} дн.</b>"
            await message.reply(
                f"🎂 Ваша дата рождения: <b>{format_birthday_date(int(existing_day), int(existing_month))}</b> ({left_str})\n\n"
                f"<i>Дата устанавливается один раз. Если нужно исправить ошибку — попросите владельца беседы (через <code>!панель</code>).</i>"
            )
        else:
            await message.reply(
                "🎂 <b>Установка дня рождения</b>\n\n"
                "Укажите день и месяц в формате <code>!др ДД.ММ</code> (например: <code>!др 15.05</code>).\n\n"
                "⚠️ <b>Внимание:</b> дату можно установить <b>только один раз</b> — внимательно проверьте её перед отправкой!\n"
                "Посмотреть календарь беседы: <code>!ближайшие др</code>"
            )
        return

    # Строгая защита от обмана и ежедневного перевыставления ДР!
    if existing_day is not None and existing_month is not None:
        await message.reply(
            f"🔒 Вы уже установили свой день рождения: "
            f"<b>{format_birthday_date(int(existing_day), int(existing_month))}</b>.\n\n"
            "Самостоятельно менять дату запрещено.\n"
            "<i>Если вы допустили ошибку при вводе — обратитесь к владельцу беседы, "
            "он может отредактировать дату через <code>!панель</code> → Участники.</i>"
        )
        return

    parsed = parse_birthday_ddmm(arg)
    if not parsed:
        await message.reply(
            "❌ Некорректная дата! Введите день и месяц в формате <code>ДД.ММ</code>.\n"
            "<b>Пример:</b> <code>!др 15.05</code>"
        )
        return

    day, month = parsed
    await db.set_birthday(chat_id, uid, day, month)
    today = datetime.now(MSK_TZ).date()
    left = days_until_birthday(day, month, today)
    left_str = "🎉 И это уже сегодня — с днём рождения!" if left == 0 else f"До праздника осталось: <b>{left} дн.</b>"

    await message.reply(
        f"🎂 <b>День рождения сохранён!</b>\n\n"
        f"📅 Ваша дата: <b>{format_birthday_date(day, month)}</b>\n"
        f"{left_str}\n\n"
        f"<i>Дата закреплена за вашим профилем. В день рождения бот поздравит вас в беседе и подарит бонус SV + XP!</i>"
    )
