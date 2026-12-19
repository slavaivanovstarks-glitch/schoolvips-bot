"""Регистрация всех роутеров бота в правильном порядке приоритета."""

from __future__ import annotations

from aiogram import Dispatcher

from handlers import (
    admin_panel,
    automod,
    blackjack,
    businesses,
    cases,
    clans,
    common,
    court,
    crocodile,
    duel,
    fun,
    gifts,
    mafia,
    marriages,
    mines,
    moderation,
    pets,
    poker,
    ranks,
    riot,
    russian_roulette,
    servers,
    tictactoe,
    voice,
    welcome,
)


def register_all_routers(dp: Dispatcher) -> None:
    """
    Порядок регистрации роутеров важен:
    1. admin_panel — FSM-состояния и команды владельца
    2. mafia — ночная тишина во время активной Мафии + !мафия / !стоп мафия
    3. automod — Анти-реклама и Стоп-слова (срабатывает ТОЛЬКО при нарушении)
    4. voice — авторасшифровка голосовых сообщений
    5. servers, welcome, ranks, moderation, marriages, pets, clans, gifts, businesses
    6. riot — !бунт / !стоп бунт (Бунт на зоне)
    7. court — !суд / !стоп суд (Суд SchoolVips)
    8. cases — !кейсы / !кейс / !инвентарь / !продать скин
    9. tictactoe, poker, duel, blackjack, crocodile, mines, russian_roulette, fun
    10. common — /start, !помощь, !профиль, !топ, !правила, !ник/!ники, !погода, репутация, заметки (catch-all ПОСЛЕДНИЙ!)
    """
    dp.include_router(admin_panel.router)
    dp.include_router(mafia.router)
    dp.include_router(automod.router)
    dp.include_router(voice.router)
    dp.include_router(servers.router)
    dp.include_router(welcome.router)
    dp.include_router(ranks.router)
    dp.include_router(moderation.router)
    dp.include_router(marriages.router)
    dp.include_router(pets.router)
    dp.include_router(clans.router)
    dp.include_router(gifts.router)
    dp.include_router(businesses.router)
    dp.include_router(riot.router)
    dp.include_router(court.router)
    dp.include_router(cases.router)
    dp.include_router(tictactoe.router)
    dp.include_router(poker.router)
    dp.include_router(duel.router)
    dp.include_router(blackjack.router)
    dp.include_router(crocodile.router)
    dp.include_router(mines.router)
    dp.include_router(russian_roulette.router)
    dp.include_router(fun.router)
    dp.include_router(common.router)
