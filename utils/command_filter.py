"""Кастомный фильтр aiogram 3 для команд с префиксом '!' (а также '+' / '-')."""

from __future__ import annotations

from typing import Any, Iterable

from aiogram.filters import BaseFilter
from aiogram.types import Message


class PrefixCommand(BaseFilter):
    """
    Фильтр команд в стиле Iris: поддерживает префикс '!' (по умолчанию),
    а также '+' / '-' (например, '+сервер IP') и многословные русские команды.

    При совпадении передаёт в хендлер аргументы:
      - cmd_args (str): текст после команды
      - cmd_matched (str): совпавшее имя команды (без префикса, в нижнем регистре)
    """

    def __init__(
        self,
        *commands: str,
        prefixes: Iterable[str] = ("!",),
        exact_prefix_forms: Iterable[str] = (),
    ) -> None:
        """
        :param commands: имена команд без префикса, например "приветствие", "установить приветствие"
        :param prefixes: допустимые префиксы, по умолчанию ("!",)
        :param exact_prefix_forms: полные формы с префиксом, например ("+сервер", "!+сервер")
        """
        forms: list[tuple[str, str]] = []  # (full_lowercase_form, clean_name)
        for cmd in commands:
            clean = cmd.strip().lower()
            for pref in prefixes:
                forms.append((f"{pref}{clean}", clean))
        for raw in exact_prefix_forms:
            full = raw.strip().lower()
            clean = full.lstrip("!+-/")
            forms.append((full, clean))

        # Сортируем от длинных к коротким, чтобы многословные команды имели приоритет
        forms.sort(key=lambda item: len(item[0]), reverse=True)
        self._forms: tuple[tuple[str, str], ...] = tuple(forms)

    async def __call__(self, message: Message) -> dict[str, Any] | bool:
        text = message.text
        if not text:
            return False
        return self.match_text(text)

    def match_text(self, text: str) -> dict[str, Any] | bool:
        """Чистая синхронная проверка строки (удобно и для юнит-тестов)."""
        stripped = text.strip()
        if not stripped:
            return False
        lowered = stripped.lower()

        for full_form, clean_name in self._forms:
            if not lowered.startswith(full_form):
                continue
            rest = stripped[len(full_form):]
            if not rest:
                return {"cmd_args": "", "cmd_matched": clean_name}
            # Граница команды: пробел, перенос строки или табуляция
            if rest[0] in (" ", "\n", "\t", "\r"):
                return {"cmd_args": rest.strip(), "cmd_matched": clean_name}
        return False
