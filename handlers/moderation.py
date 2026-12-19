"""Админские команды модерации: !кик, !бан, !разбан, !мут (только на срок!), !размут, !удалить, !пред, !история."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatPermissions, Message

from config import Config
from database.db import Database
from services.admin_log import send_moderation_log
from services.permissions import can_act_on_target, has_permission
from services.scheduler import restore_user_chat_permissions
from services.target_resolver import resolve_target_user
from services.time_parser import parse_duration_prefix
from utils.command_filter import PrefixCommand
from utils.constants import MAX_MUTE_SECONDS, MIN_MUTE_SECONDS
from utils.formatting import esc, format_datetime, format_duration_ru, user_mention

router = Router(name="moderation")

MUTE_PERMISSIONS = ChatPermissions(
    can_send_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
)

LOCK_CHAT_PERMISSIONS = ChatPermissions(
    can_send_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
)

UNLOCK_CHAT_PERMISSIONS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("кик", "kick"),
)
async def cmd_kick(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!кик — исключить участника из беседы."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_kick"
    ):
        await message.reply("❌ У вас недостаточно прав для использования команды <code>!кик</code>.")
        return

    target, reason = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "📝 Ответьте на сообщение нарушителя или укажите <code>@username</code> / <code>ID</code>.\n"
            "<b>Пример:</b> <code>!кик флуд</code> (ответом на сообщение)"
        )
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    try:
        # Стандартный кик в Telegram: ban + немедленный unban, чтобы человек мог вернуться по ссылке
        await bot.ban_chat_member(chat_id=message.chat.id, user_id=target.user_id)
        await bot.unban_chat_member(
            chat_id=message.chat.id, user_id=target.user_id, only_if_banned=True
        )
    except TelegramAPIError as exc:
        await message.reply(
            f"❌ Не удалось исключить участника (проверьте права администратора у бота).\n"
            f"<code>{esc(str(exc))}</code>"
        )
        return

    reason_text = reason.strip() or "Не указана"
    await db.add_punishment(
        chat_id=message.chat.id,
        user_id=target.user_id,
        moderator_id=message.from_user.id,
        action="kick",
        reason=reason_text,
        duration_seconds=None,
        expires_at=None,
        is_active=0,
    )

    await message.reply(
        f"👢 <b>Участник исключён (Кик)</b>\n\n"
        f"👤 Пользователь: {user_mention(target.user_id, target.full_name)}\n"
        f"🛡 Модератор: {user_mention(message.from_user.id, message.from_user.full_name)}\n"
        f"📄 Причина: <i>{esc(reason_text)}</i>"
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label="👢 Кик",
        reason=reason_text,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("бан", "ban"),
)
async def cmd_ban(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!бан [срок | навсегда] [причина] — заблокировать пользователя на срок или навсегда."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_ban"
    ):
        await message.reply("❌ У вас недостаточно прав для использования команды <code>!бан</code>.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "📝 Ответьте на сообщение нарушителя или укажите <code>@username</code> / <code>ID</code>.\n"
            "<b>Примеры:</b>\n"
            "• <code>!бан 1д оскорбления</code> — бан на 1 день\n"
            "• <code>!бан 2ч 30м спам</code> — бан на 2 ч. 30 мин.\n"
            "• <code>!бан навсегда реклама</code> — бан навсегда\n"
            "• <code>!бан реклама</code> — бан навсегда"
        )
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    duration_sec, is_perm, reason = parse_duration_prefix(rest)
    now_ts = int(time.time())
    until_dt: datetime | None = None
    expires_at: int | None = None

    if duration_sec is not None and not is_perm:
        if duration_sec < 60:
            await message.reply("❌ Минимальный срок временного бана — <b>1 минута</b>.")
            return
        expires_at = now_ts + duration_sec
        # Telegram воспринимает until_date > 366 дней как вечный бан; для сроков <= 365д передаём until_date
        if duration_sec <= 365 * 86400:
            until_dt = datetime.now(timezone.utc) + timedelta(seconds=duration_sec)
        duration_label = format_duration_ru(duration_sec)
    else:
        duration_sec = None
        expires_at = None
        until_dt = None
        duration_label = "Навсегда ♾"

    try:
        await bot.ban_chat_member(
            chat_id=message.chat.id,
            user_id=target.user_id,
            until_date=until_dt,
        )
    except TelegramAPIError as exc:
        await message.reply(
            f"❌ Не удалось забанить участника (убедитесь, что бот — администратор беседы).\n"
            f"<code>{esc(str(exc))}</code>"
        )
        return

    reason_text = reason.strip() or "Не указана"
    await db.add_punishment(
        chat_id=message.chat.id,
        user_id=target.user_id,
        moderator_id=message.from_user.id,
        action="ban",
        reason=reason_text,
        duration_seconds=duration_sec,
        expires_at=expires_at,
        is_active=1,
    )

    until_line = f"\n⏳ Истекает: <code>{format_datetime(expires_at)}</code>" if expires_at else ""
    await message.reply(
        f"🔨 <b>Пользователь заблокирован (Бан)</b>\n\n"
        f"👤 Нарушитель: {user_mention(target.user_id, target.full_name)}\n"
        f"🛡 Модератор: {user_mention(message.from_user.id, message.from_user.full_name)}\n"
        f"⏱ Срок: <b>{duration_label}</b>{until_line}\n"
        f"📄 Причина: <i>{esc(reason_text)}</i>"
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label="🔨 Бан",
        duration_seconds=duration_sec,
        permanent=(duration_sec is None),
        reason=reason_text,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("разбан", "unban"),
)
async def cmd_unban(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!разбан — снять бан с пользователя."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_ban"
    ):
        await message.reply("❌ У вас недостаточно прав для снятия бана.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "📝 Укажите пользователя ответом, по <code>@username</code> или по <code>ID</code>.\n"
            "<b>Пример:</b> <code>!разбан @username</code>"
        )
        return

    try:
        await bot.unban_chat_member(
            chat_id=message.chat.id, user_id=target.user_id, only_if_banned=True
        )
    except TelegramAPIError as exc:
        await message.reply(f"❌ Не удалось разбанить пользователя: <code>{esc(str(exc))}</code>")
        return

    await db.deactivate_punishments(message.chat.id, target.user_id, "ban")
    await db.add_punishment(
        chat_id=message.chat.id,
        user_id=target.user_id,
        moderator_id=message.from_user.id,
        action="unban",
        reason="Снят модератором",
        duration_seconds=None,
        expires_at=None,
        is_active=0,
    )

    await message.reply(
        f"✅ Пользователь {user_mention(target.user_id, target.full_name)} <b>разбанен</b>!"
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label="✅ Разбан",
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("мут", "mute"),
)
async def cmd_mute(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """
    !мут <срок> [причина] — временно запретить отправку сообщений.
    ВАЖНО: По требованиям проекта выдать мут НАВСЕГДА нельзя!
    """
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_mute"
    ):
        await message.reply("❌ У вас недостаточно прав для использования команды <code>!мут</code>.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "📝 Ответьте на сообщение нарушителя или укажите <code>@username</code> / <code>ID</code> и <b>обязательно срок</b>.\n"
            "<b>Примеры:</b>\n"
            "• <code>!мут 15м флуд</code>\n"
            "• <code>!мут 2ч оскорбления</code>\n"
            "• <code>!мут 1д 12ч нарушение правил</code>\n\n"
            "⚠️ <i>Навсегда выдать мут нельзя (от 1 минуты до 30 дней).</i>"
        )
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    duration_sec, is_perm, reason = parse_duration_prefix(rest)

    if is_perm or duration_sec is None:
        await message.reply(
            "❌ <b>Навсегда выдать мут нельзя!</b>\n"
            "Обязательно укажите конкретный срок блокировки (от 1 минуты до 30 дней).\n"
            "<b>Пример:</b> <code>!мут 30м флуд</code>"
        )
        return

    if duration_sec < MIN_MUTE_SECONDS:
        await message.reply("❌ Минимальный срок мута — <b>1 минута</b> (например, <code>!мут 1м</code>).")
        return

    if duration_sec > MAX_MUTE_SECONDS:
        await message.reply(
            "❌ Максимальный срок мута — <b>30 дней</b> (навсегда мут выдавать нельзя).\n"
            "Для бессрочной блокировки используйте <code>!бан</code>."
        )
        return

    now_ts = int(time.time())
    expires_at = now_ts + duration_sec
    until_dt = datetime.now(timezone.utc) + timedelta(seconds=duration_sec)

    try:
        await bot.restrict_chat_member(
            chat_id=message.chat.id,
            user_id=target.user_id,
            permissions=MUTE_PERMISSIONS,
            until_date=until_dt,
        )
    except TelegramAPIError as exc:
        await message.reply(
            f"❌ Не удалось выдать мут (проверьте права бота и убедитесь, что это супергруппа).\n"
            f"<code>{esc(str(exc))}</code>"
        )
        return

    reason_text = reason.strip() or "Не указана"
    await db.add_punishment(
        chat_id=message.chat.id,
        user_id=target.user_id,
        moderator_id=message.from_user.id,
        action="mute",
        reason=reason_text,
        duration_seconds=duration_sec,
        expires_at=expires_at,
        is_active=1,
    )

    await message.reply(
        f"🔇 <b>Выдан мут</b>\n\n"
        f"👤 Нарушитель: {user_mention(target.user_id, target.full_name)}\n"
        f"🛡 Модератор: {user_mention(message.from_user.id, message.from_user.full_name)}\n"
        f"⏱ Срок: <b>{format_duration_ru(duration_sec)}</b>\n"
        f"⏳ До: <code>{format_datetime(expires_at)}</code>\n"
        f"📄 Причина: <i>{esc(reason_text)}</i>"
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label="🔇 Мут",
        duration_seconds=duration_sec,
        reason=reason_text,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("размут", "unmute"),
)
async def cmd_unmute(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!размут — досрочно снять мут с пользователя."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_mute"
    ):
        await message.reply("❌ У вас недостаточно прав для снятия мута.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Ответьте на сообщение участника или укажите <code>@username</code> / <code>ID</code>.")
        return

    try:
        await restore_user_chat_permissions(bot, message.chat.id, target.user_id)
    except TelegramAPIError as exc:
        await message.reply(f"❌ Не удалось снять мут: <code>{esc(str(exc))}</code>")
        return

    await db.deactivate_punishments(message.chat.id, target.user_id, "mute")
    await db.add_punishment(
        chat_id=message.chat.id,
        user_id=target.user_id,
        moderator_id=message.from_user.id,
        action="unmute",
        reason="Снят модератором",
        duration_seconds=None,
        expires_at=None,
        is_active=0,
    )

    await message.reply(
        f"🔊 С участника {user_mention(target.user_id, target.full_name)} <b>снят мут</b>! Он снова может писать."
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label="🔊 Размут",
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    F.text,
    F.text.func(lambda t: t.strip().lower() in {"!удалить", "!дел", "!del"}),
)
async def cmd_delete_message(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """!удалить — удалить указанное (ответом) сообщение для всех участников беседы."""
    if not message.from_user:
        return

    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_delete"
    ):
        await message.reply("❌ У вас недостаточно прав для удаления сообщений.")
        return

    if not message.reply_to_message:
        await message.reply(
            "📝 Ответьте командой <code>!удалить</code> на сообщение, которое нужно удалить для всех."
        )
        return

    target_msg = message.reply_to_message
    try:
        await bot.delete_message(chat_id=message.chat.id, message_id=target_msg.message_id)
    except TelegramAPIError as exc:
        await message.reply(
            f"❌ Не удалось удалить сообщение (возможно, оно старше 48 часов или у бота нет права удаления).\n"
            f"<code>{esc(str(exc))}</code>"
        )
        return

    # Также тихо удаляем саму команду "!удалить", чтобы не засорять чат
    try:
        await bot.delete_message(chat_id=message.chat.id, message_id=message.message_id)
    except TelegramAPIError:
        pass
    if target_msg.from_user:
        await send_moderation_log(
            bot,
            db,
            message.chat.id,
            admin_id=message.from_user.id,
            admin_name=message.from_user.full_name,
            target_id=target_msg.from_user.id,
            target_name=target_msg.from_user.full_name,
            action_label="🗑 Удаление сообщения",
        )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("банлист", "баны"),
)
async def cmd_banlist(message: Message, db: Database) -> None:
    """Показать список активных банов беседы."""
    bans = await db.get_active_punishments(message.chat.id, "ban", limit=30)
    if not bans:
        await message.reply("🕊 В бан-листе беседы сейчас чисто — активных банов нет!")
        return

    now = int(time.time())
    lines = [f"🔨 <b>Активные баны беседы ({len(bans)}):</b>\n"]
    for idx, b in enumerate(bans, start=1):
        uid = int(b["user_id"])
        uname = b["user_name"] or f"ID {uid}"
        if b["expires_at"]:
            rem = max(0, int(b["expires_at"]) - now)
            term = f"осталось {format_duration_ru(rem, compact=True)}"
        else:
            term = "навсегда"
        lines.append(
            f"{idx}. {user_mention(uid, uname)} (<code>{uid}</code>) — <b>{term}</b>\n"
            f"   └ <i>{esc(b['reason'] or 'без причины')}</i>"
        )
    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("мутлист", "муты"),
)
async def cmd_mutelist(message: Message, db: Database) -> None:
    """Показать список активных мутов беседы."""
    mutes = await db.get_active_punishments(message.chat.id, "mute", limit=30)
    now = int(time.time())
    active = [m for m in mutes if not m["expires_at"] or int(m["expires_at"]) > now]
    if not active:
        await message.reply("🔊 Сейчас в беседе нет замученных участников.")
        return

    lines = [f"🔇 <b>Активные муты ({len(active)}):</b>\n"]
    for idx, m in enumerate(active, start=1):
        uid = int(m["user_id"])
        uname = m["user_name"] or f"ID {uid}"
        rem = max(0, int(m["expires_at"]) - now) if m["expires_at"] else 0
        lines.append(
            f"{idx}. {user_mention(uid, uname)} — осталось <b>{format_duration_ru(rem, compact=True)}</b>\n"
            f"   └ <i>{esc(m['reason'] or 'без причины')}</i>"
        )
    await message.reply("\n".join(lines))


# ==============================================================================
# Iris-стиль: предупреждения (!пред, !снять пред, !преды), !история, !закрепить, !чат
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("снять пред", "разпред", "unwarn"),
)
async def cmd_unwarn(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Снять 1 предупреждение с участника."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_warn"
    ):
        await message.reply("❌ У вас недостаточно прав для снятия предупреждений.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Ответьте на сообщение участника или укажите <code>@username</code>.")
        return

    member = await db.ensure_member(message.chat.id, target.user_id)
    warns = int(member["warns_count"])
    if warns <= 0:
        await message.reply(f"ℹ️ У {user_mention(target.user_id, target.full_name)} нет активных предупреждений.")
        return

    new_warns = warns - 1
    await db.set_member_fields(message.chat.id, target.user_id, warns_count=new_warns)
    await db.add_punishment(
        chat_id=message.chat.id,
        user_id=target.user_id,
        moderator_id=message.from_user.id,
        action="unwarn",
        reason="Снято модератором",
        duration_seconds=None,
        expires_at=None,
        is_active=0,
    )
    chat = await db.ensure_chat(message.chat.id)
    await message.reply(
        f"✅ С {user_mention(target.user_id, target.full_name)} снято предупреждение. "
        f"Текущее количество: <b>{new_warns}/{chat['max_warns']}</b>."
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label=f"♻️ Снятие предупреждения ({new_warns}/{chat['max_warns']})",
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("пред", "варн", "warn"),
)
async def cmd_warn(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Выдать предупреждение (при достижении лимита — автомут или автобан)."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_warn"
    ):
        await message.reply("❌ У вас недостаточно прав для выдачи предупреждений.")
        return

    target, reason = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "📝 Ответьте на сообщение участника или укажите <code>@username</code>.\n"
            "<b>Пример:</b> <code>!пред мат в чате</code>"
        )
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    chat = await db.ensure_chat(message.chat.id)
    member = await db.ensure_member(message.chat.id, target.user_id)
    max_warns = max(1, int(chat["max_warns"]))
    new_warns = int(member["warns_count"]) + 1
    reason_text = reason.strip() or "Нарушение правил"

    await db.add_punishment(
        chat_id=message.chat.id,
        user_id=target.user_id,
        moderator_id=message.from_user.id,
        action="warn",
        reason=reason_text,
        duration_seconds=None,
        expires_at=None,
        is_active=0,
    )

    if new_warns >= max_warns:
        await db.set_member_fields(message.chat.id, target.user_id, warns_count=0)
        auto_action = chat["warn_action"]
        auto_note = ""
        if auto_action == "ban":
            try:
                await bot.ban_chat_member(chat_id=message.chat.id, user_id=target.user_id)
                await db.add_punishment(
                    chat_id=message.chat.id,
                    user_id=target.user_id,
                    moderator_id=message.from_user.id,
                    action="ban",
                    reason=f"Достигнут лимит предупреждений ({max_warns}/{max_warns})",
                    duration_seconds=None,
                    expires_at=None,
                    is_active=1,
                )
                auto_note = "\n🔨 <b>Автонаказание:</b> пользователь забанен за лимит предупреждений!"
            except TelegramAPIError:
                auto_note = "\n⚠️ Не удалось применить автобан (проверьте права бота)."
        else:
            mute_sec = max(MIN_MUTE_SECONDS, min(int(chat["warn_mute_seconds"]), MAX_MUTE_SECONDS))
            now_ts = int(time.time())
            expires_at = now_ts + mute_sec
            try:
                await bot.restrict_chat_member(
                    chat_id=message.chat.id,
                    user_id=target.user_id,
                    permissions=MUTE_PERMISSIONS,
                    until_date=datetime.now(timezone.utc) + timedelta(seconds=mute_sec),
                )
                await db.add_punishment(
                    chat_id=message.chat.id,
                    user_id=target.user_id,
                    moderator_id=message.from_user.id,
                    action="mute",
                    reason=f"Достигнут лимит предупреждений ({max_warns}/{max_warns})",
                    duration_seconds=mute_sec,
                    expires_at=expires_at,
                    is_active=1,
                )
                auto_note = f"\n🔇 <b>Автонаказание:</b> мут на {format_duration_ru(mute_sec)}!"
            except TelegramAPIError:
                auto_note = "\n⚠️ Не удалось применить автомут (проверьте права бота)."

        await message.reply(
            f"⚠️ <b>Предупреждение ({max_warns}/{max_warns})</b>\n\n"
            f"👤 Нарушитель: {user_mention(target.user_id, target.full_name)}\n"
            f"📄 Причина: <i>{esc(reason_text)}</i>{auto_note}"
        )
        await send_moderation_log(
            bot,
            db,
            message.chat.id,
            admin_id=message.from_user.id,
            admin_name=message.from_user.full_name,
            target_id=target.user_id,
            target_name=target.full_name,
            action_label=f"⚠️ Предупреждение ({max_warns}/{max_warns} → автонаказание)",
            duration_seconds=(None if auto_action == "ban" else mute_sec),
            permanent=(auto_action == "ban"),
            reason=reason_text,
        )
        return

    await db.set_member_fields(message.chat.id, target.user_id, warns_count=new_warns)
    await message.reply(
        f"⚠️ <b>Выдано предупреждение ({new_warns}/{max_warns})</b>\n\n"
        f"👤 Нарушитель: {user_mention(target.user_id, target.full_name)}\n"
        f"🛡 Модератор: {user_mention(message.from_user.id, message.from_user.full_name)}\n"
        f"📄 Причина: <i>{esc(reason_text)}</i>"
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label=f"⚠️ Предупреждение ({new_warns}/{max_warns})",
        reason=reason_text,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("преды", "варны"),
)
async def cmd_warns_info(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Посмотреть количество предупреждений у себя или участника."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name

    chat = await db.ensure_chat(message.chat.id)
    member = await db.ensure_member(message.chat.id, uid)
    await message.reply(
        f"⚠️ Предупреждения {user_mention(uid, uname)}: "
        f"<b>{member['warns_count']}/{chat['max_warns']}</b>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("история", "нарушения"),
)
async def cmd_punishment_history(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Показать историю наказаний участника (как в Iris)."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name

    history = await db.get_user_punishment_history(message.chat.id, uid, limit=10)
    if not history:
        await message.reply(
            f"✨ У {user_mention(uid, uname)} чистая история — нарушений не зафиксировано!"
        )
        return

    icons = {
        "ban": "🔨 Бан",
        "unban": "✅ Разбан",
        "mute": "🔇 Мут",
        "unmute": "🔊 Размут",
        "kick": "👢 Кик",
        "warn": "⚠️ Пред",
        "unwarn": "♻️ Снятие преда",
    }
    lines = [f"📋 <b>История модерации {user_mention(uid, uname)}:</b>\n"]
    for item in history:
        label = icons.get(item["action"], item["action"])
        dt_str = format_datetime(int(item["created_at"]))
        dur = (
            f" ({format_duration_ru(int(item['duration_seconds']), compact=True)})"
            if item["duration_seconds"]
            else ""
        )
        lines.append(f"• <b>{label}{dur}</b> — {dt_str}\n  └ <i>{esc(item['reason'] or '—')}</i>")
    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("закрепить", "пин", "pin"),
)
async def cmd_pin(message: Message, bot: Bot, db: Database, config: Config) -> None:
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_pin"
    ):
        await message.reply("❌ У вас нет права закреплять сообщения.")
        return
    if not message.reply_to_message:
        await message.reply("📌 Ответьте командой <code>!закрепить</code> на нужное сообщение.")
        return
    try:
        await bot.pin_chat_message(
            chat_id=message.chat.id,
            message_id=message.reply_to_message.message_id,
            disable_notification=False,
        )
        await message.reply("📌 Сообщение закреплено!")
    except TelegramAPIError as exc:
        await message.reply(f"❌ Не удалось закрепить сообщение: <code>{esc(str(exc))}</code>")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("открепить", "unpin"),
)
async def cmd_unpin(message: Message, bot: Bot, db: Database, config: Config) -> None:
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_pin"
    ):
        await message.reply("❌ У вас нет права откреплять сообщения.")
        return
    try:
        if message.reply_to_message:
            await bot.unpin_chat_message(
                chat_id=message.chat.id, message_id=message.reply_to_message.message_id
            )
        else:
            await bot.unpin_chat_message(chat_id=message.chat.id)
        await message.reply("📌 Сообщение откреплено.")
    except TelegramAPIError as exc:
        await message.reply(f"❌ Не удалось открепить сообщение: <code>{esc(str(exc))}</code>")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("чат закрыть", "закрыть чат", "тишина"),
)
async def cmd_lock_chat(message: Message, bot: Bot, db: Database, config: Config) -> None:
    """Закрыть чат для обычных участников (режим тишины)."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_ban"
    ):
        await message.reply("❌ Режим тишины доступен старшей администрации и владельцу.")
        return
    try:
        await bot.set_chat_permissions(
            chat_id=message.chat.id,
            permissions=LOCK_CHAT_PERMISSIONS,
            use_independent_chat_permissions=True,
        )
        await message.reply(
            "🔒 <b>Режим тишины включён!</b> Обычные участники временно не могут писать.\n"
            "Открыть чат: <code>!чат открыть</code>"
        )
    except TelegramAPIError as exc:
        await message.reply(f"❌ Не удалось закрыть чат: <code>{esc(str(exc))}</code>")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("чат открыть", "открыть чат"),
)
async def cmd_unlock_chat(message: Message, bot: Bot, db: Database, config: Config) -> None:
    """Открыть чат для всех участников."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_ban"
    ):
        await message.reply("❌ Открыть чат может старшая администрация или владелец.")
        return
    try:
        await bot.set_chat_permissions(
            chat_id=message.chat.id,
            permissions=UNLOCK_CHAT_PERMISSIONS,
            use_independent_chat_permissions=True,
        )
        await message.reply("🔓 <b>Чат открыт!</b> Все участники снова могут общаться.")
    except TelegramAPIError as exc:
        await message.reply(f"❌ Не удалось открыть чат: <code>{esc(str(exc))}</code>")


# ==============================================================================
# Общий сбор (!общий сбор) — массовое уведомление участников с настройкой по рангам
# ==============================================================================
_CALL_ALL_COOLDOWN: dict[int, float] = {}  # chat_id -> monotonic_ts
_CALL_ALL_COOLDOWN_SEC = 60.0
_CALL_ALL_BATCH_SIZE = 5  # Telegram отправляет push-уведомление максимум 5 упомянутым на 1 сообщение


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("общий сбор", "сбор", "созвать всех"),
)
async def cmd_call_all(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!общий сбор [текст] — уведомить всех участников беседы (право can_call_all настраивается в админ-панели)."""
    if not message.from_user:
        return

    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_call_all"
    ):
        await message.reply(
            "❌ У вашего ранга нет доступа к команде <code>!общий сбор</code>.\n"
            "<i>Владелец беседы может выдать это право нужному рангу через <code>!панель</code> → «Ранги и права».</i>"
        )
        return

    now = time.monotonic()
    last_call = _CALL_ALL_COOLDOWN.get(message.chat.id, 0.0)
    if (now - last_call) < _CALL_ALL_COOLDOWN_SEC:
        rem = int(_CALL_ALL_COOLDOWN_SEC - (now - last_call)) + 1
        await message.reply(f"⏳ Подождите <b>{rem} сек.</b> перед повторным общим сбором.")
        return

    members = await db.list_all_chat_members(message.chat.id)
    targets = [
        m
        for m in members
        if int(m["user_id"]) not in (message.from_user.id, bot.id)
    ]
    if not targets:
        await message.reply("ℹ️ В базе беседы пока нет других участников для оповещения.")
        return

    _CALL_ALL_COOLDOWN[message.chat.id] = now

    caller_link = user_mention(message.from_user.id, message.from_user.full_name)
    extra_text = f"\n\n💬 <b>{esc(cmd_args.strip()[:500])}</b>" if cmd_args.strip() else ""
    reply_target_id = (
        message.reply_to_message.message_id if message.reply_to_message else message.message_id
    )

    header_msg = await bot.send_message(
        chat_id=message.chat.id,
        text=f"📢 {caller_link} объявил(а) общий сбор! ({len(targets)}){extra_text}",
        reply_to_message_id=reply_target_id,
    )

    # Отправляем пачки по 5 реальных упоминаний (невидимый символ \u2060 внутри тега <a>),
    # чтобы КАЖДЫЙ участник получил push-уведомление, а чат остался чистым и аккуратным!
    for i in range(0, len(targets), _CALL_ALL_BATCH_SIZE):
        batch = targets[i : i + _CALL_ALL_BATCH_SIZE]
        hidden_mentions = "".join(
            f'<a href="tg://user?id={int(m["user_id"])}">\u2060</a>' for m in batch
        )
        try:
            await bot.send_message(
                chat_id=message.chat.id,
                text=f"⬆️ Общий сбор ({len(batch)}){hidden_mentions}",
                reply_to_message_id=header_msg.message_id,
            )
        except TelegramAPIError:
            break
        if i + _CALL_ALL_BATCH_SIZE < len(targets):
            await asyncio.sleep(0.45)
