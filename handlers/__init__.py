"""Регистрация всех роутеров бота в правильном порядке приоритета."""

from __future__ import annotations

from aiogram import Dispatcher

from handlers import (
    admin_panel,
    blackjack,
    businesses,
    clans,
    common,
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
    3. voice — авторасшифровка голосовых сообщений (идёт после mafia, чтобы ночью не расшифровывать)
    4. servers — +сервер, -сервер, !сервер
    5. welcome — приветствия (+приветствие / -приветствие / !приветствие)
    6. ranks — !ранги, !кто админ, !создать/переименовать/удалить ранг, !повысить/!снять
    7. moderation — !кик, !бан, !мут, !удалить, !пред, !снять пред, !общий сбор
    8. marriages — !брак, !браки, !развод, !брачная ночь, !родить, !ребёнок
    9. pets — !питомцы, !питомец, !купить питомца
    10. clans — !клан, !создать клан, !топ кланов
    11. gifts — !подарки, !подарить подарок, !мои подарки (ДО fun, чтобы не пересекалось с RP !подарить)
    12. businesses — !бизнесы, !бизнес, !топ бизнесов
    13. tictactoe — !крестики / !крестики нолики
    14. poker — !покер
    15. duel — !дуэль / !дуэль на диглах
    16. blackjack — !блэкджек / !21 (с настраиваемым КД)
    17. crocodile — !крокодил / !стоп крокодил + проверка угаданных слов (с настраиваемым КД)
    18. mines — !сапёр <ставка> [мин] (с настраиваемым КД)
    19. russian_roulette — !русская рулетка / !рр [ставка] (с настраиваемым КД)
    20. fun — !кнб, !рулетка, RP-действия, !вероятность, !награда, !ферма
    21. common — /start, !помощь, !профиль, !топ, !правила, !ник/!ники, !погода, репутация, заметки (catch-all ПОСЛЕДНИЙ!)
    """
    dp.include_router(admin_panel.router)
    dp.include_router(mafia.router)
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
    dp.include_router(tictactoe.router)
    dp.include_router(poker.router)
    dp.include_router(duel.router)
    dp.include_router(blackjack.router)
    dp.include_router(crocodile.router)
    dp.include_router(mines.router)
    dp.include_router(russian_roulette.router)
    dp.include_router(fun.router)
    dp.include_router(common.router)
