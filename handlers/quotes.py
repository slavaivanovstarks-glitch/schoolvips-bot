"""Цитатник беседы: +цитата, !цитата, !цитаты, !-цитата, защита от флуда и !запретить/разрешить цитаты."""

from __future__ import annotations

import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from services.admin_log import send_moderation_log
from services.permissions import can_act_on_target, has_permission
from services.target_resolver import resolve_target_user
from services.time_parser import parse_duration_prefix
from utils.command_filter import PrefixCommand
from utils.constants import QUOTE_ADD_COOLDOWN_SECONDS
from utils.formatting import esc, format_datetime, format_duration_ru, user_mention

router = Router(name="quotes")

_QUOTES_PER_PAGE = 8


def _format_quote_card(q: dict) -> str:
    author = esc((q.get("author_name") or "Неизвестно").strip())
    body = esc((q.get("quote_text") or "").strip())
    created = format_datetime(int(q.get("created_at") or 0))
    return (
        f"💬 <b>Цитата #{q['id']}</b>\n\n"
        f"<blockquote>«{body}»</blockquote>\n"
        f"— <b>{author}</b> • <i>{created}</i>"
    )


async def _render_quotes_page(
    db: Database,
    chat_id: int,
    author_id: int | None,
    page: int,
    author_label: str = "",
) -> tuple[str, InlineKeyboardMarkup | None]:
    page = max(0, page)
    rows, total = await db.list_quotes(
        chat_id, author_id=author_id, limit=_QUOTES_PER_PAGE, offset=page * _QUOTES_PER_PAGE
    )
    if total == 0:
        if author_id:
            return f"📭 У участника <b>{esc(author_label or str(author_id))}</b> пока нет сохранённых цитат.", None
        return (
            "📭 <b>Цитатник беседы пока пуст.</b>\n"
            "Ответьте на любое смешное или яркое сообщение командой <code>+цитата</code>!",
            None,
        )

    total_pages = max(1, (total + _QUOTES_PER_PAGE - 1) // _QUOTES_PER_PAGE)
    page = min(page, total_pages - 1)
    if not rows and page > 0:
        rows, total = await db.list_quotes(
            chat_id, author_id=author_id, limit=_QUOTES_PER_PAGE, offset=page * _QUOTES_PER_PAGE
        )

    header = (
        f"📚 <b>Цитаты участника {esc(author_label)}</b> (всего: {total})"
        if author_id
        else f"📚 <b>Цитатник беседы SchoolVips</b> (всего: {total})"
    )
    lines = [header, ""]
    for q in rows:
        snippet = (q["quote_text"] or "").replace("\n", " ").strip()
        if len(snippet) > 95:
            snippet = snippet[:92] + "…"
        lines.append(f"<b>#{q['id']}</b> — <b>{esc(q['author_name'])}</b>: «{esc(snippet)}»")

    lines.append(
        f"\n<i>Страница {page + 1}/{total_pages} • "
        "Случайная: <code>!цитата</code> • Удалить: <code>!-цитата ID</code></i>"
    )

    kb_rows: list[list[InlineKeyboardButton]] = []
    if total_pages > 1:
        aid_token = author_id if author_id is not None else 0
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(
                    text="◀️ Назад", callback_data=f"qt:pg:{chat_id}:{aid_token}:{page - 1}"
                )
            )
        if page + 1 < total_pages:
            nav.append(
                InlineKeyboardButton(
                    text="Вперёд ▶️", callback_data=f"qt:pg:{chat_id}:{aid_token}:{page + 1}"
                )
            )
        if nav:
            kb_rows.append(nav)

    return "\n".join(lines), (InlineKeyboardMarkup(inline_keyboard=kb_rows) if kb_rows else None)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "добавить цитату",
        "сохранить цитату",
        exact_prefix_forms=("+цитата", "!+цитата"),
    ),
)
async def cmd_add_quote(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """+цитата (ответом на сообщение) — сохранить цитату в цитатник беседы."""
    if not message.from_user:
        return

    uid = message.from_user.id
    chat_id = message.chat.id
    member = await db.ensure_member(chat_id, uid)
    now = int(time.time())

    # 1. Проверка запрета на создание цитат (срок или навсегда)
    ban_until = int(member.get("quote_ban_until") or 0)
    if ban_until == -1:
        await message.reply("🚫 Вам <b>навсегда</b> запрещено добавлять цитаты в этой беседе.")
        return
    if ban_until > now:
        rem = ban_until - now
        await message.reply(
            f"🚫 Вам временно запрещено добавлять цитаты.\n"
            f"⏳ Осталось: <b>{format_duration_ru(rem)}</b>."
        )
        return
    if ban_until > 0 and ban_until <= now:
        await db.set_member_fields(chat_id, uid, quote_ban_until=0)

    # 2. Анти-флуд перезарядка (для обычных участников)
    can_manage = await has_permission(bot, db, config, chat_id, uid, "can_manage_quotes")
    if not can_manage:
        last_q = int(member.get("last_quote_at") or 0)
        if last_q > 0 and (now - last_q) < QUOTE_ADD_COOLDOWN_SECONDS:
            rem = QUOTE_ADD_COOLDOWN_SECONDS - (now - last_q)
            await message.reply(
                f"⏳ Анти-флуд: подождите <b>{format_duration_ru(rem)}</b> перед добавлением следующей цитаты."
            )
            return

    reply = message.reply_to_message
    if not reply:
        await message.reply(
            "💬 <b>Как сохранить цитату:</b>\n"
            "Ответьте на сообщение участника командой <code>+цитата</code>."
        )
        return

    quote_text = (reply.text or reply.caption or "").strip()
    if not quote_text:
        await message.reply("❌ В этом сообщении нет текста (подписи), который можно сохранить в цитатник.")
        return
    if len(quote_text) > 700:
        quote_text = quote_text[:697] + "…"

    author_id: int | None = None
    author_name = "Неизвестный участник"
    if reply.from_user:
        author_id = reply.from_user.id
        am = await db.get_member_with_user(chat_id, author_id)
        nick = (am.get("nickname") or "").strip()
        author_name = nick or reply.from_user.full_name or f"ID {author_id}"

    saved = await db.add_quote(
        chat_id=chat_id,
        author_id=author_id,
        author_name=author_name,
        quote_text=quote_text,
        added_by=uid,
    )
    await db.set_member_fields(chat_id, uid, last_quote_at=now)
    await message.reply(f"✅ <b>Цитата сохранена!</b>\n\n{_format_quote_card(saved)}")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("цитата"),
)
async def cmd_show_quote(message: Message, cmd_args: str, db: Database) -> None:
    """!цитата [ID] — показать случайную цитату беседы или цитату по номеру."""
    arg = cmd_args.strip().lstrip("#")
    if arg:
        if not arg.isdigit():
            await message.reply("💬 Использование: <code>!цитата</code> (случайная) или <code>!цитата 5</code> (по номеру).")
            return
        q = await db.get_quote_by_id(message.chat.id, int(arg))
        if not q:
            await message.reply(f"❌ Цитата <b>#{arg}</b> не найдена в цитатнике этой беседы.")
            return
        await message.reply(_format_quote_card(q))
        return

    q = await db.get_random_quote(message.chat.id)
    if not q:
        await message.reply(
            "📭 В цитатнике беседы пока нет ни одной цитаты.\n"
            "Ответьте на сообщение участника командой <code>+цитата</code>!"
        )
        return
    await message.reply(_format_quote_card(q))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("цитаты", "цитатник"),
)
async def cmd_list_quotes(
    message: Message, cmd_args: str, bot: Bot, db: Database
) -> None:
    """!цитаты [@user] — показать список сохранённых цитат беседы."""
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    author_id = target.user_id if target else None
    author_label = target.full_name if target else ""
    text, kb = await _render_quotes_page(db, message.chat.id, author_id, page=0, author_label=author_label)
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("qt:pg:"))
async def cb_quotes_page(callback: CallbackQuery, db: Database) -> None:
    if not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 5:
        return
    chat_id = int(parts[2])
    aid_raw = int(parts[3])
    page = int(parts[4])
    author_id = aid_raw if aid_raw != 0 else None
    author_label = ""
    if author_id:
        u = await db.get_member_with_user(chat_id, author_id)
        author_label = (u.get("nickname") or u.get("full_name") or f"ID {author_id}").strip()
    text, kb = await _render_quotes_page(db, chat_id, author_id, page=page, author_label=author_label)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "удалить цитату",
        exact_prefix_forms=("-цитата", "!-цитата"),
    ),
)
async def cmd_delete_quote(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!-цитата <ID> — удалить цитату из цитатника беседы."""
    if not message.from_user:
        return

    raw_id = cmd_args.strip().lstrip("#")
    if not raw_id.isdigit():
        await message.reply(
            "🗑 Укажите номер цитаты для удаления.\n"
            "<b>Пример:</b> <code>!-цитата 3</code> • Посмотреть номера: <code>!цитаты</code>"
        )
        return

    qid = int(raw_id)
    q = await db.get_quote_by_id(message.chat.id, qid)
    if not q:
        await message.reply(f"❌ Цитата <b>#{qid}</b> не найдена.")
        return

    uid = message.from_user.id
    can_manage = await has_permission(bot, db, config, message.chat.id, uid, "can_manage_quotes")
    if not can_manage and int(q["added_by"]) != uid:
        await message.reply("❌ Удалять чужие цитаты могут только ранги с правом управления цитатником.")
        return

    await db.delete_quote(message.chat.id, qid)
    await message.reply(f"🗑 Цитата <b>#{qid}</b> удалена из цитатника беседы.")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("запретить цитаты", "мут цитат", "бан цитат"),
)
async def cmd_ban_quotes(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!запретить цитаты [@user|ответ] [срок|навсегда] — отключить участнику возможность добавлять цитаты."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_manage_quotes"
    ):
        await message.reply("❌ У вашего ранга нет права управлять ограничениями цитатника.")
        return

    target, rest = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply(
            "🚫 <b>Запрет создания цитат</b>\n\n"
            "Ответьте на сообщение участника или укажите <code>@username</code> и срок:\n"
            "• <code>!запретить цитаты 2ч</code> — запретить на 2 часа\n"
            "• <code>!запретить цитаты 7д</code> — запретить на 7 дней\n"
            "• <code>!запретить цитаты навсегда</code> — запретить бессрочно"
        )
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    rest_clean = rest.strip()
    low = rest_clean.lower()
    permanent = False
    duration_sec: int | None = None
    reason = ""

    if not rest_clean or low.startswith(("навсегда", "перманент", "forever", "perm", "бессрочно")):
        permanent = True
        parts = rest_clean.split(maxsplit=1)
        reason = parts[1].strip() if len(parts) > 1 else ""
        quote_ban_until = -1
    else:
        parsed_sec, rem_reason = parse_duration_prefix(rest_clean)
        if not parsed_sec or parsed_sec <= 0:
            await message.reply(
                "❌ Не удалось распознать срок! Укажите срок (например <code>30м</code>, <code>2ч</code>, <code>7д</code>) "
                "или <code>навсегда</code>."
            )
            return
        duration_sec = parsed_sec
        reason = rem_reason.strip()
        quote_ban_until = int(time.time()) + duration_sec

    await db.set_member_fields(message.chat.id, target.user_id, quote_ban_until=quote_ban_until)
    term_str = "<b>навсегда</b>" if permanent else f"на <b>{format_duration_ru(duration_sec or 0)}</b>"
    reason_line = f"\n📝 Причина: <i>{esc(reason)}</i>" if reason else ""

    await message.reply(
        f"🚫 Участнику {user_mention(target.user_id, target.full_name)} отключена возможность добавлять цитаты {term_str}.{reason_line}"
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label="🚫 Запрет на цитаты",
        duration_seconds=duration_sec,
        permanent=permanent,
        reason=reason,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("разрешить цитаты", "размут цитат", "разбан цитат"),
)
async def cmd_unban_quotes(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!разрешить цитаты [@user|ответ] — вернуть участнику право добавлять цитаты."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_manage_quotes"
    ):
        await message.reply("❌ У вашего ранга нет права управлять ограничениями цитатника.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target:
        await message.reply("📝 Ответьте на сообщение участника или укажите <code>@username</code>.")
        return

    ok, err = await can_act_on_target(
        bot, db, config, message.chat.id, message.from_user.id, target.user_id
    )
    if not ok:
        await message.reply(f"❌ {err}")
        return

    await db.set_member_fields(message.chat.id, target.user_id, quote_ban_until=0)
    await message.reply(
        f"✅ Участнику {user_mention(target.user_id, target.full_name)} возвращена возможность добавлять цитаты!"
    )
    await send_moderation_log(
        bot,
        db,
        message.chat.id,
        admin_id=message.from_user.id,
        admin_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        action_label="✅ Снят запрет на цитаты",
    )
