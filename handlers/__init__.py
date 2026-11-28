"""Регистрация всех роутеров бота в правильном порядке приоритета."""

from __future__ import annotations

from aiogram import Dispatcher

from handlers import (
    admin_panel,
    common,
    fun,
    marriages,
    moderation,
    pets,
    ranks,
    servers,
    welcome,
)


def register_all_routers(dp: Dispatcher) -> None:
    """
    Порядок регистрации роутеров важен:
    1. admin_panel — FSM-состояния и команды владельца
    2. servers — +сервер, -сервер, !сервер
    3. welcome — приветствия и вход новых участников
    4. moderation — !кик, !бан, !мут, !удалить, !пред, !снять пред
    5. ranks — !ранги, !кто админ, !создать/переименовать/удалить ранг, !повысить/!снять
    6. marriages — !брак, !браки, !развод
    7. pets — !питомцы, !питомец, !купить питомца
    8. fun — !кнб, RP-действия, !вероятность, !награда, !ферма
    9. common — /start, !помощь, !профиль, !топ, !правила, репутация, заметки (catch-all ПОСЛЕДНИЙ!)
    """
    dp.include_router(admin_panel.router)
    dp.include_router(servers.router)
    dp.include_router(welcome.router)
    dp.include_router(ranks.router)
    dp.include_router(moderation.router)
    dp.include_router(marriages.router)
    dp.include_router(pets.router)
    dp.include_router(fun.router)
    dp.include_router(common.router)
