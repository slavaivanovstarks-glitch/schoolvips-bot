"""Движок Техасского Холдема (Покер): колода, раздача и точная оценка всех 10 комбинаций."""

from __future__ import annotations

import itertools
import random
from collections import Counter
from dataclasses import dataclass

SUITS: tuple[str, ...] = ("♠️", "♥️", "♦️", "♣️")
SUIT_ORDER: dict[str, int] = {"♣️": 0, "♦️": 1, "♥️": 2, "♠️": 3}

RANK_LABELS: dict[int, str] = {
    2: "2",
    3: "3",
    4: "4",
    5: "5",
    6: "6",
    7: "7",
    8: "8",
    9: "9",
    10: "10",
    11: "J",
    12: "Q",
    13: "K",
    14: "A",
}

HAND_CATEGORY_NAMES: dict[int, str] = {
    9: "👑 Роял-флеш",
    8: "🔥 Стрит-флеш",
    7: "💎 Каре",
    6: "🏠 Фулл-хаус",
    5: "🌊 Флеш",
    4: "📈 Стрит",
    3: "🎯 Сет (Тройка)",
    2: "✌️ Две пары",
    1: "☝️ Пара",
    0: "🃏 Старшая карта",
}


@dataclass(frozen=True, slots=True)
class Card:
    rank: int  # 2..14 (14 = Ace)
    suit: str  # ♠️ ♥️ ♦️ ♣️

    def __str__(self) -> str:
        return f"{RANK_LABELS[self.rank]}{self.suit}"


def create_shuffled_deck() -> list[Card]:
    deck = [Card(rank=r, suit=s) for r in range(2, 15) for s in SUITS]
    random.shuffle(deck)
    return deck


def format_cards(cards: list[Card]) -> str:
    return " ".join(str(c) for c in cards)


def _evaluate_five(cards: tuple[Card, ...]) -> tuple[int, tuple[int, ...]]:
    """Оценить ровно 5 карт. Возвращает (category_id, tiebreaker_ranks_tuple)."""
    ranks = sorted((c.rank for c in cards), reverse=True)
    suits = [c.suit for c in cards]
    is_flush = len(set(suits)) == 1

    # Проверка стрита (включая A-2-3-4-5)
    unique_ranks = sorted(set(ranks), reverse=True)
    is_straight = False
    straight_high = 0
    if len(unique_ranks) == 5:
        if unique_ranks[0] - unique_ranks[4] == 4:
            is_straight = True
            straight_high = unique_ranks[0]
        elif unique_ranks == [14, 5, 4, 3, 2]:
            is_straight = True
            straight_high = 5

    if is_flush and is_straight:
        if straight_high == 14:
            return 9, (14,)  # Роял-флеш
        return 8, (straight_high,)  # Стрит-флеш

    counts = Counter(ranks)
    # Сортируем по (частота убыв., ранг убыв.)
    grouped = sorted(counts.items(), key=lambda item: (item[1], item[0]), reverse=True)
    freq_pattern = [cnt for _, cnt in grouped]
    ordered_ranks = tuple(r for r, _ in grouped)

    if freq_pattern == [4, 1]:
        return 7, ordered_ranks  # Каре
    if freq_pattern == [3, 2]:
        return 6, ordered_ranks  # Фулл-хаус
    if is_flush:
        return 5, tuple(ranks)   # Флеш
    if is_straight:
        return 4, (straight_high,)  # Стрит
    if freq_pattern == [3, 1, 1]:
        return 3, ordered_ranks  # Сет
    if freq_pattern == [2, 2, 1]:
        return 2, ordered_ranks  # Две пары
    if freq_pattern == [2, 1, 1, 1]:
        return 1, ordered_ranks  # Пара
    return 0, tuple(ranks)       # Старшая карта


def evaluate_best_hand(hole_cards: list[Card], community_cards: list[Card]) -> tuple[tuple[int, tuple[int, ...]], str]:
    """
    Найти сильнейшую 5-карточную комбинацию из 2 карманных + 5 общих карт.
    Возвращает: (score_tuple, human_readable_name).
    """
    all_cards = hole_cards + community_cards
    best_score: tuple[int, tuple[int, ...]] = (-1, ())
    for combo in itertools.combinations(all_cards, 5):
        score = _evaluate_five(combo)
        if score > best_score:
            best_score = score
    return best_score, HAND_CATEGORY_NAMES[best_score[0]]


def hole_tiebreaker(hole_cards: list[Card]) -> tuple[tuple[int, int], ...]:
    """Гарантированный тайбрейк по карманным картам (ранг, масть), чтобы всегда был ровно 1 победитель."""
    return tuple(
        sorted(((c.rank, SUIT_ORDER[c.suit]) for c in hole_cards), reverse=True)
    )
