"""Регистрация всех роутеров бота в правильном порядке приоритета."""

from __future__ import annotations

from aiogram import Dispatcher

from handlers import (
    admin_panel,
    common,
    fun,
    mafia,
    marriages,
    moderation,
    pets,
    poker,
    ranks,
    servers,
    tictactoe,
    welcome,
)


def register_all_routers(dp: Dispatcher) -> None:
    """
    Порядок регистрации роутеров важен:
    1. admin_panel — FSM-состояния и команды владельца
    2. mafia — ночная тишина во время активной Мафии + !мафия / !стоп мафия
    3. servers — +сервер, -сервер, !сервер
    4. welcome — приветствия (+приветствие / -приветствие / !приветствие)
    5. ranks — !ранги, !кто админ, !создать/переименовать/удалить ранг, !повысить/!снять
    6. moderation — !кик, !бан, !мут, !удалить, !пред, !снять пред
    7. marriages — !брак, !браки, !развод, !брачная ночь, !родить, !ребёнок
    8. pets — !питомцы, !питомец, !купить питомца
    9. tictactoe — !крестики / !крестики нолики
    10. poker — !покер
    11. fun — !кнб, !рулетка, RP-действия, !вероятность, !награда, !ферма
    12. common — /start, !помощь, !профиль, !топ, !правила, !ник/!ники, !погода, репутация, заметки (catch-all ПОСЛЕДНИЙ!)
    """
    dp.include_router(admin_panel.router)
    dp.include_router(mafia.router)
    dp.include_router(servers.router)
    dp.include_router(welcome.router)
    dp.include_router(ranks.router)
    dp.include_router(moderation.router)
    dp.include_router(marriages.router)
    dp.include_router(pets.router)
    dp.include_router(tictactoe.router)
    dp.include_router(poker.router)
    dp.include_router(fun.router)
    dp.include_router(common.router)
