"""Регистрация всех роутеров бота в правильном порядке приоритета."""

from __future__ import annotations

from aiogram import Dispatcher

from handlers import (
    achievements,
    admin_panel,
    aim_trainer,
    analytics,
    automod,
    battleship,
    birthdays,
    blackjack,
    businesses,
    captcha,
    cases,
    clans,
    common,
    confessions,
    court,
    crocodile,
    duel,
    fun,
    gartic,
    gifts,
    guess,
    mafia,
    marriages,
    mines,
    moderation,
    pets,
    phone,
    poker,
    quotes,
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
    5. servers, captcha, welcome, ranks, moderation, analytics
    6. quotes, birthdays, achievements, confessions
    7. marriages, pets, clans, gifts, businesses
    8. riot, court, cases
    9. tictactoe, poker, duel, blackjack, crocodile, mines, russian_roulette, guess, fun
    10. common — /start, !помощь, !профиль, !топ, !правила, !ник/!ники, !погода, репутация, заметки (catch-all ПОСЛЕДНИЙ!)
    """
    dp.include_router(admin_panel.router)
    dp.include_router(mafia.router)
    dp.include_router(automod.router)
    dp.include_router(voice.router)
    dp.include_router(servers.router)
    dp.include_router(captcha.router)
    dp.include_router(welcome.router)
    dp.include_router(ranks.router)
    dp.include_router(moderation.router)
    dp.include_router(analytics.router)
    dp.include_router(quotes.router)
    dp.include_router(birthdays.router)
    dp.include_router(achievements.router)
    dp.include_router(confessions.router)
    dp.include_router(marriages.router)
    dp.include_router(pets.router)
    dp.include_router(clans.router)
    dp.include_router(gifts.router)
    dp.include_router(businesses.router)
    dp.include_router(riot.router)
    dp.include_router(court.router)
    dp.include_router(gartic.router)
    dp.include_router(phone.router)
    dp.include_router(battleship.router)
    dp.include_router(aim_trainer.router)
    dp.include_router(cases.router)
    dp.include_router(tictactoe.router)
    dp.include_router(poker.router)
    dp.include_router(duel.router)
    dp.include_router(blackjack.router)
    dp.include_router(crocodile.router)
    dp.include_router(mines.router)
    dp.include_router(russian_roulette.router)
    dp.include_router(guess.router)
    dp.include_router(fun.router)
    dp.include_router(common.router)
