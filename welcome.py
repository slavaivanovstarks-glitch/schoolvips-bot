"""Модуль приветствий (!приветствие, автоприветствие при входе нового участника)."""

from __future__ import annotations

import logging
import time
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import ChatMemberUpdatedFilter, IS_MEMBER, IS_NOT_MEMBER
from aiogram.types import ChatMemberUpdated, Message, User

from config import Config
from database.db import Database
from handlers.captcha import start_member_captcha
from services.permissions import get_telegram_chat_creator_id, has_permission, is_chat_owner
from utils.command_filter import PrefixCommand
from utils.constants import BOT_DISPLAY_NAME, DEFAULT_WELCOME_TEXT
from utils.formatting import MSK_TZ, esc, user_mention

logger = logging.getLogger(__name__)
router = Router(name="welcome")

# Защита от двойного срабатывания chat_member + new_chat_members: (chat_id, user_id) -> monotonic_ts
_RECENT_WELCOMES: dict[tuple[int, int], float] = {}
_DEDUP_WINDOW_SEC = 20.0


def _cleanup_dedup_cache(now: float) -> None:
    if len(_RECENT_WELCOMES) > 500:
        stale = [k for k, ts in _RECENT_WELCOMES.items() if now - ts > _DEDUP_WINDOW_SEC]
        for k in stale:
            _RECENT_WELCOMES.pop(k, None)


async def render_welcome_text(
    bot: Bot,
    db: Database,
    chat_id: int,
    chat_title: str,
    user: User,
) -> str | None:
    """
    Сформировать текст приветствия с подстановкой всех переменных.
    Возвращает None, если приветствие было явно удалено командой -приветствие.
    """
    chat = await db.ensure_chat(chat_id, title=chat_title)
    raw_welcome = chat["welcome_text"]
    if raw_welcome == "":
        return None
    template = DEFAULT_WELCOME_TEXT if raw_welcome is None else raw_welcome

    try:
        members_count = await bot.get_chat_member_count(chat_id)
    except TelegramAPIError:
        stats = await db.get_chat_stats(chat_id)
        members_count = max(1, stats.get("members", 1))

    mention = user_mention(user.id, user.full_name)
    username_str = f"@{esc(user.username)}" if user.username else mention

    replacements = {
        "{name}": mention,
        "{user}": mention,
        "{username}": username_str,
        "{chat}": esc(chat_title or chat["title"] or "SchoolVips"),
        "{count}": str(members_count),
        "{rules}": "<code>!правила</code>",
    }
    rendered = template
    for key, val in replacements.items():
        rendered = rendered.replace(key, val)
    return rendered


async def _send_safe_html(bot: Bot, chat_id: int, text: str, reply_to_message_id: int | None = None) -> None:
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_to_message_id=reply_to_message_id,
            disable_web_page_preview=True,
        )
    except TelegramBadRequest:
        # Если в кастомном приветствии некорректные HTML-теги — отправляем безопасно экранированным
        await bot.send_message(
            chat_id=chat_id,
            text=esc(text),
            reply_to_message_id=reply_to_message_id,
            disable_web_page_preview=True,
        )


async def send_welcome_now(
    bot: Bot, db: Database, chat_id: int, chat_title: str, user: User
) -> None:
    """Отправить приветственное сообщение участнику (если приветствие включено)."""
    chat = await db.ensure_chat(chat_id, title=chat_title)
    if not chat["welcome_enabled"]:
        return

    text = await render_welcome_text(bot, db, chat_id, chat_title, user)
    if text is None:
        return
    try:
        await _send_safe_html(bot, chat_id, text)
    except TelegramAPIError as exc:
        logger.warning("Не удалось отправить приветствие в чат %s: %s", chat_id, exc)


async def _send_welcome_for_user(
    bot: Bot, db: Database, config: Config, chat_id: int, chat_title: str, user: User
) -> None:
    if user.is_bot:
        return

    now = time.monotonic()
    _cleanup_dedup_cache(now)
    key = (chat_id, user.id)
    last_ts = _RECENT_WELCOMES.get(key)
    if last_ts is not None and (now - last_ts) < _DEDUP_WINDOW_SEC:
        return
    _RECENT_WELCOMES[key] = now

    await db.upsert_user(user.id, user.username, user.first_name, user.last_name, user.full_name)
    chat = await db.ensure_chat(chat_id, title=chat_title)
    await db.ensure_member(chat_id, user.id)

    # Учитываем вход нового участника в часовой аналитике (МСК)
    now_msk = datetime.now(MSK_TZ)
    await db.record_hourly_stat(
        chat_id, now_msk.strftime("%Y-%m-%d"), now_msk.hour, joins_delta=1
    )

    # Анти-бот капча (включена по умолчанию; владелец беседы проходит без проверки)
    if int(chat.get("captcha_enabled", 1)) == 1:
        owner = await is_chat_owner(bot, db, config, chat_id, user.id)
        if not owner:
            started = await start_member_captcha(bot, db, chat_id, chat_title, user)
            if started:
                return

    await send_welcome_now(bot, db, chat_id, chat_title, user)


@router.chat_member(ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def on_chat_member_joined(
    event: ChatMemberUpdated, bot: Bot, db: Database, config: Config
) -> None:
    """Автоприветствие (и анти-бот капча) при входе нового участника через chat_member."""
    if event.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    user = event.new_chat_member.user
    await _send_welcome_for_user(bot, db, config, event.chat.id, event.chat.title or "", user)


@router.my_chat_member(ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def on_bot_added_to_group(event: ChatMemberUpdated, bot: Bot, db: Database) -> None:
    """Приветственное сообщение самого бота при добавлении в беседу."""
    if event.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    await db.ensure_chat(event.chat.id, title=event.chat.title or "")
    await get_telegram_chat_creator_id(bot, db, event.chat.id)
    try:
        await bot.send_message(
            chat_id=event.chat.id,
            text=(
                f"👋 Привет! Я — <b>{esc(BOT_DISPLAY_NAME)}</b>, фирменный чат-менеджер проекта <b>SchoolVips</b>!\n\n"
                "Для полноценной работы (удаление сообщений, мут, бан, кик и автоприветствие) "
                "выдайте мне права <b>администратора</b> беседы.\n\n"
                "📌 С чего начать:\n"
                "• <code>!помощь</code> — список всех команд\n"
                "• <code>!панель</code> — главная админ-панель владельца\n"
                "• <code>+сервер IP:PORT</code> — подключить сервер CS 1.6"
            ),
        )
    except TelegramAPIError:
        pass


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    F.new_chat_members,
)
async def on_new_chat_members_service_msg(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """Резервный обработчик входа новых участников (дедуплицируется с chat_member)."""
    if not message.new_chat_members:
        return
    for user in message.new_chat_members:
        if user.id == bot.id:
            await db.ensure_chat(message.chat.id, title=message.chat.title or "")
            await get_telegram_chat_creator_id(bot, db, message.chat.id)
            continue
        await _send_welcome_for_user(
            bot, db, config, message.chat.id, message.chat.title or "", user
        )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "установить приветствие",
        "задать приветствие",
        exact_prefix_forms=("+приветствие", "!+приветствие"),
    ),
)
async def cmd_set_welcome(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Установить текст приветствия беседы (+приветствие <текст>)."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_set_welcome"
    ):
        await message.reply("❌ У вас недостаточно прав для изменения приветствия.")
        return

    new_text = cmd_args.strip()
    if not new_text and message.reply_to_message:
        new_text = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()

    if not new_text:
        await message.reply(
            "📝 Укажите новый текст приветствия или ответьте этой командой на готовое сообщение.\n\n"
            "<b>Пример:</b>\n"
            "<code>+приветствие Добро пожаловать в SchoolVips, {name}! Пиши !сервер для онлайна.</code>\n\n"
            "<b>Доступные переменные:</b>\n"
            "• <code>{name}</code> — упоминание участника\n"
            "• <code>{username}</code> — @username\n"
            "• <code>{chat}</code> — название беседы\n"
            "• <code>{count}</code> — число участников\n"
            "• <code>{rules}</code> — подсказка на !правила"
        )
        return

    if len(new_text) > 3500:
        await message.reply("❌ Текст приветствия слишком длинный (максимум 3500 символов).")
        return

    await db.update_chat_fields(message.chat.id, welcome_text=new_text, welcome_enabled=1)
    await message.reply(
        "✅ Новое приветствие успешно установлено и включено!\n"
        "Проверить его можно командой <code>!приветствие</code>."
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "удалить приветствие",
        exact_prefix_forms=("-приветствие", "!-приветствие"),
    ),
)
async def cmd_delete_welcome(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """Удалить текущее приветствие беседы (-приветствие)."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_set_welcome"
    ):
        await message.reply("❌ У вас недостаточно прав для удаления приветствия.")
        return

    await db.update_chat_fields(message.chat.id, welcome_text="", welcome_enabled=0)
    await message.reply(
        "🗑 Текущее приветствие <b>удалено</b>, автоприветствие отключено.\n"
        "Задать новое: <code>+приветствие &lt;текст&gt;</code> • Вернуть стандарт: <code>!приветствие сброс</code>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("приветствие"),
)
async def cmd_welcome(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Показать приветствие (!приветствие) или управлять им (вкл/выкл/сброс/помощь)."""
    if not message.from_user:
        return

    sub = cmd_args.strip()
    sub_lower = sub.lower()

    if not sub:
        rendered = await render_welcome_text(
            bot, db, message.chat.id, message.chat.title or "", message.from_user
        )
        if rendered is None:
            await message.reply(
                "ℹ️ Приветствие в беседе сейчас не установлено (удалено).\n"
                "Установить новое: <code>+приветствие &lt;текст&gt;</code> • "
                "Вернуть стандартное: <code>!приветствие сброс</code>"
            )
            return
        await _send_safe_html(bot, message.chat.id, rendered, reply_to_message_id=message.message_id)
        return

    if sub_lower in ("помощь", "help", "переменные"):
        await message.reply(
            "👋 <b>Управление приветствием:</b>\n\n"
            "• <code>!приветствие</code> — показать текущее приветствие\n"
            "• <code>+приветствие &lt;текст&gt;</code> — задать новое приветствие (можно ответом на сообщение)\n"
            "• <code>-приветствие</code> — удалить текущее приветствие\n"
            "• <code>!приветствие вкл</code> / <code>!приветствие выкл</code> — включить/выключить автоприветствие\n"
            "• <code>!приветствие сброс</code> — вернуть стандартное приветствие SchoolVips\n\n"
            "<b>Переменные для текста:</b>\n"
            "<code>{name}</code>, <code>{username}</code>, <code>{chat}</code>, <code>{count}</code>, <code>{rules}</code>"
        )
        return

    # Остальные подкоманды требуют права can_set_welcome
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_set_welcome"
    ):
        await message.reply("❌ Изменять настройки приветствия может только старшая администрация или владелец.")
        return

    if sub_lower in ("вкл", "on", "включить"):
        await db.update_chat_fields(message.chat.id, welcome_enabled=1)
        await message.reply("✅ Автоматическое приветствие новых участников <b>включено</b>.")
        return

    if sub_lower in ("выкл", "off", "выключить"):
        await db.update_chat_fields(message.chat.id, welcome_enabled=0)
        await message.reply("🔕 Автоматическое приветствие новых участников <b>выключено</b>.")
        return

    if sub_lower in ("сброс", "reset", "стандарт"):
        await db.update_chat_fields(message.chat.id, welcome_text=None, welcome_enabled=1)
        await message.reply("🔄 Приветствие сброшено к стандартному шаблону <b>SchoolVips</b>.")
        return

    # Если администратор написал "!приветствие <новый текст>" напрямую — также поддерживаем
    if len(sub) > 3500:
        await message.reply("❌ Текст приветствия слишком длинный (максимум 3500 символов).")
        return

    await db.update_chat_fields(message.chat.id, welcome_text=sub, welcome_enabled=1)
    await message.reply(
        "✅ Приветствие обновлено! Проверить: <code>!приветствие</code>."
    )
