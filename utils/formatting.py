"""Форматирование сообщений, HTML-экранирование, уровни и прогресс-бары."""

from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone

from utils.constants import XP_PER_LEVEL

# Московское время (МСК, UTC+3) для всех отображаемых дат, мутов, банов и истории
MSK_TZ = timezone(timedelta(hours=3))


def esc(text: str | None) -> str:
    """Безопасное экранирование текста для Telegram HTML parse_mode."""
    if not text:
        return ""
    return html.escape(str(text), quote=True)


def user_mention(user_id: int, name: str | None) -> str:
    """Кликабельное HTML-упоминание пользователя."""
    display = esc((name or "").strip() or f"ID {user_id}")
    return f'<a href="tg://user?id={user_id}">{display}</a>'


def calculate_level(xp: int) -> tuple[int, int, int]:
    """
    Вычислить уровень пользователя по его опыту.
    Возвращает кортеж: (уровень, опыт_на_текущем_уровне, опыт_до_следующего_уровня).
    """
    safe_xp = max(0, int(xp))
    level = 1 + (safe_xp // XP_PER_LEVEL)
    current_in_level = safe_xp % XP_PER_LEVEL
    return level, current_in_level, XP_PER_LEVEL


def xp_for_level(level: int) -> int:
    """Минимальный опыт для достижения указанного уровня (уровень >= 1)."""
    return max(0, (max(1, int(level)) - 1) * XP_PER_LEVEL)


def progress_bar(current: int, maximum: int, length: int = 10) -> str:
    """Текстовая полоса прогресса."""
    if maximum <= 0:
        return "░" * length
    ratio = max(0.0, min(1.0, current / maximum))
    filled = round(ratio * length)
    return "█" * filled + "░" * (length - filled)


def format_coins(amount: int) -> str:
    """Красивое форматирование валюты SV-коинов."""
    formatted = f"{int(amount):,}".replace(",", " ")
    return f"{formatted} SV"


def format_date(ts: int) -> str:
    """Форматировать Unix timestamp в дату ДД.ММ.ГГГГ (МСК)."""
    dt = datetime.fromtimestamp(ts, tz=MSK_TZ)
    return dt.strftime("%d.%m.%Y")


def format_datetime(ts: int) -> str:
    """Форматировать Unix timestamp в ДД.ММ.ГГГГ ЧЧ:ММ МСК."""
    dt = datetime.fromtimestamp(ts, tz=MSK_TZ)
    return dt.strftime("%d.%m.%Y %H:%M МСК")


def format_duration_ru(seconds: int, compact: bool = False) -> str:
    """Отформатировать длительность в секундах на русском языке."""
    total = max(0, int(seconds))
    if total == 0:
        return "0 сек." if compact else "менее секунды"

    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)

    months, rem_days = divmod(days, 30)

    parts: list[str] = []
    if compact:
        if months:
            parts.append(f"{months}мес")
        if rem_days:
            parts.append(f"{rem_days}д")
        if hours and not months:
            parts.append(f"{hours}ч")
        if minutes and not months and not rem_days:
            parts.append(f"{minutes}м")
        if not parts:
            parts.append(f"{secs}с")
        return " ".join(parts)

    if months:
        parts.append(f"{months} {_plural(months, 'месяц', 'месяца', 'месяцев')}")
    if rem_days:
        parts.append(f"{rem_days} {_plural(rem_days, 'день', 'дня', 'дней')}")
    if hours:
        parts.append(f"{hours} {_plural(hours, 'час', 'часа', 'часов')}")
    if minutes and not months:
        parts.append(f"{minutes} {_plural(minutes, 'минута', 'минуты', 'минут')}")
    if not parts:
        parts.append(f"{secs} {_plural(secs, 'секунда', 'секунды', 'секунд')}")
    return " ".join(parts[:3])


def _plural(n: int, form1: str, form2: str, form5: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return form5
    last = n % 10
    if last == 1:
        return form1
    if 2 <= last <= 4:
        return form2
    return form5


def format_playtime(seconds: float) -> str:
    """Отформатировать время игрока на сервере CS 1.6."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}ч {minutes:02d}м"
    if minutes > 0:
        return f"{minutes}м {secs:02d}с"
    return f"{secs}с"
