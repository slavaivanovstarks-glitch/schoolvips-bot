"""Парсер длительности наказаний на русском и английском языках."""

from __future__ import annotations

import re

# Единицы времени в секундах
_UNIT_SECONDS: dict[str, int] = {
    # Секунды
    "с": 1,
    "сек": 1,
    "секунд": 1,
    "секунда": 1,
    "секунды": 1,
    "s": 1,
    "sec": 1,
    # Минуты
    "м": 60,
    "мин": 60,
    "минута": 60,
    "минуты": 60,
    "минут": 60,
    "m": 60,
    "min": 60,
    # Часы
    "ч": 3600,
    "час": 3600,
    "часа": 3600,
    "часов": 3600,
    "h": 3600,
    "hr": 3600,
    "hour": 3600,
    "hours": 3600,
    # Дни
    "д": 86400,
    "дн": 86400,
    "день": 86400,
    "дня": 86400,
    "дней": 86400,
    "d": 86400,
    "day": 86400,
    "days": 86400,
    # Недели
    "н": 7 * 86400,
    "нед": 7 * 86400,
    "неделя": 7 * 86400,
    "недели": 7 * 86400,
    "недель": 7 * 86400,
    "w": 7 * 86400,
    "week": 7 * 86400,
    "weeks": 7 * 86400,
    # Месяцы (30 дней)
    "мес": 30 * 86400,
    "месяц": 30 * 86400,
    "месяца": 30 * 86400,
    "месяцев": 30 * 86400,
    "mo": 30 * 86400,
    "mon": 30 * 86400,
    # Годы (365 дней)
    "г": 365 * 86400,
    "год": 365 * 86400,
    "года": 365 * 86400,
    "лет": 365 * 86400,
    "y": 365 * 86400,
    "yr": 365 * 86400,
}

PERMANENT_KEYWORDS = frozenset({
    "навсегда",
    "пермач",
    "перм",
    "вечно",
    "perm",
    "permanent",
    "forever",
    "inf",
    "∞",
})

_TOKEN_PAIR_RE = re.compile(r"^(\d+)([а-яёa-z]+)$", re.IGNORECASE)


def parse_duration_prefix(text: str) -> tuple[int | None, bool, str]:
    """
    Извлечь длительность из начала строки аргументов (после выделения цели).

    Возвращает кортеж: (seconds | None, is_explicit_permanent, remaining_reason_text)
    Примеры:
      "30м флуд в чате" -> (1800, False, "флуд в чате")
      "1д 12ч оск"      -> (129600, False, "оск")
      "2ч30м спам"      -> (9000, False, "спам")
      "навсегда читы"   -> (None, True, "читы")
      "флуд"            -> (None, False, "флуд")
    """
    stripped = text.strip()
    if not stripped:
        return None, False, ""

    tokens = stripped.split()
    if not tokens:
        return None, False, ""

    first_lower = tokens[0].lower()
    if first_lower in PERMANENT_KEYWORDS:
        return None, True, " ".join(tokens[1:]).strip()

    total_seconds = 0
    consumed = 0
    idx = 0

    while idx < len(tokens):
        tok = tokens[idx]
        # Вариант 1: слитный токен (например "2ч30м" или "15мин")
        combined_matches = list(re.finditer(r"(\d+)([а-яёa-z]+)", tok, re.IGNORECASE))
        if combined_matches and "".join(m.group(0) for m in combined_matches) == tok:
            all_valid = all(m.group(2).lower() in _UNIT_SECONDS for m in combined_matches)
            if all_valid:
                for m in combined_matches:
                    total_seconds += int(m.group(1)) * _UNIT_SECONDS[m.group(2).lower()]
                idx += 1
                consumed = idx
                continue

        # Вариант 2: раздельный токен ("30 минут", "2 часа")
        if tok.isdigit() and idx + 1 < len(tokens):
            unit = tokens[idx + 1].lower().rstrip(".,")
            if unit in _UNIT_SECONDS:
                total_seconds += int(tok) * _UNIT_SECONDS[unit]
                idx += 2
                consumed = idx
                continue

        # Вариант 3: простое число в самом начале без единицы (интерпретируем только если ничего не распарсилось — не трогаем, чтобы не путать с причиной)
        break

    if consumed == 0:
        return None, False, stripped

    remaining = " ".join(tokens[consumed:]).strip()
    return total_seconds, False, remaining
