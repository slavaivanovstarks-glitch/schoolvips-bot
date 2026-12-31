"""
SchoolVips | Менеджер — Фирменный Telegram-бот для беседы игрового проекта SchoolVips (CS 1.6).

Точка входа: запуск бота, инициализация БД SQLite, фонового планировщика и polling.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats

from config import Config
from database.db import Database
from handlers import register_all_routers
from middlewares.activity import ActivityMiddleware
from services.gartic_web import start_gartic_web_server
from services.scheduler import (
    birthday_greeting_worker,
    children_care_worker,
    new_year_greeting_worker,
    punishment_expiration_worker,
)

logger = logging.getLogger("schoolvips")


def setup_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    # Снижаем шум от aiogram event logs
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


async def configure_bot_profile(bot: Bot, config: Config) -> None:
    """Настроить описание и приватные команды бота при старте."""
    try:
        await bot.set_my_commands(
            commands=[
                BotCommand(command="start", description="О боте SchoolVips | Менеджер"),
                BotCommand(command="admin", description="Главная админ-панель владельца"),
                BotCommand(command="confess", description="Отправить анонимное признание в беседу"),
                BotCommand(command="help", description="Справочник всех команд (!помощь)"),
            ],
            scope=BotCommandScopeAllPrivateChats(),
        )
    except TelegramAPIError as exc:
        logger.debug("Не удалось обновить список команд бота: %s", exc)


async def main() -> None:
    config = Config.from_env()
    setup_logging(config.log_level)

    db = Database(config.database_path)
    await db.connect()
    logger.info("База данных подключена: %s", config.database_path)

    stt_engine = (
        "Deepgram (Nova-3 / Nova-2)"
        if config.deepgram_api_key
        else "AssemblyAI"
        if config.assemblyai_api_key
        else "Groq Whisper"
        if config.groq_api_key
        else "OpenAI Whisper"
        if config.openai_api_key
        else "встроенный бесплатный Google STT"
    )
    logger.info("Движок расшифровки голосовых (STT): %s", stt_engine)

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    # Внедряем зависимости (db и config) во все хендлеры aiogram 3
    dp["db"] = db
    dp["config"] = config

    # Регистрируем middleware автоучёта пользователей и активности
    activity_mw = ActivityMiddleware(db)
    dp.message.middleware(activity_mw)
    dp.callback_query.middleware(activity_mw)

    # Подключаем все модули команд
    register_all_routers(dp)

    await configure_bot_profile(bot, config)

    # Запускаем встроенный веб-сервер Mini App Paint для игры «Гартик»
    gartic_web_runner = await start_gartic_web_server(config.web_port)
    if config.webapp_url:
        logger.info("Gartic Paint Mini App URL: %s/gartic/draw", config.webapp_url)
    else:
        logger.info(
            "WEBAPP_URL не задан — Гартик работает в режиме отправки рисунков фото в ЛС "
            "(для встроенного Paint включите домен на Bothost и укажите WEBAPP_URL)."
        )

    # Запускаем фоновые планировщики (наказания, уход за детьми и поздравления с ДР)
    scheduler_task = asyncio.create_task(
        punishment_expiration_worker(bot, db, interval_seconds=30),
        name="punishment_scheduler",
    )
    children_task = asyncio.create_task(
        children_care_worker(bot, db, interval_seconds=300),
        name="children_care_scheduler",
    )
    birthday_task = asyncio.create_task(
        birthday_greeting_worker(bot, db, interval_seconds=1800),
        name="birthday_scheduler",
    )
    new_year_task = asyncio.create_task(
        new_year_greeting_worker(bot, db),
        name="new_year_scheduler",
    )

    try:
        me = await bot.get_me()
        logger.info(
            "Бот '%s' (@%s, ID=%s) успешно запущен! Ожидание событий...",
            config.bot_name,
            me.username,
            me.id,
        )
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        for task in (scheduler_task, children_task, birthday_task, new_year_task):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if gartic_web_runner is not None:
            try:
                await gartic_web_runner.cleanup()
            except Exception:
                pass
        await bot.session.close()
        await db.close()
        logger.info("Бот корректно остановлен.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
