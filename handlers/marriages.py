"""Система браков (!брак, !мой брак, !развод, !браки с категориями SchoolVips)."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    get_marriage_tier,
    get_next_marriage_tier,
)
from utils.formatting import esc, format_date, format_duration_ru, user_mention

router = Router(name="marriages")

PROPOSAL_TTL_SECONDS = 300  # 5 минут на ответ
MARRIAGES_PER_PAGE = 8


@dataclass
class MarriageProposal:
    proposal_id: str
    chat_id: int
    proposer_id: int
    proposer_name: str
    target_id: int
    target_name: str
    created_at: float


_PROPOSALS: dict[str, MarriageProposal] = {}


def _cleanup_proposals() -> None:
    now = time.monotonic()
    expired = [k for k, p in _PROPOSALS.items() if now - p.created_at > PROPOSAL_TTL_SECONDS]
    for k in expired:
        _PROPOSALS.pop(k, None)


def _format_marriage_card(marriage: dict) -> str:
    now = int(time.time())
    married_at = int(marriage["married_at"])
    duration = max(0, now - married_at)
    tier = get_marriage_tier(duration)
    next_tier, days_left = get_next_marriage_tier(duration)

    u1 = user_mention(int(marriage["user1_id"]), marriage["user1_name"])
    u2 = user_mention(int(marriage["user2_id"]), marriage["user2_name"])

    lines = [
        f"{tier.emoji} <b>Свидетельство о браке SchoolVips</b>\n",
        f"👩‍❤️‍👨 Пара: {u1} + {u2}",
        f"🏷 Статус: <b>{tier.emoji} {esc(tier.title)}</b>",
        f"📅 Дата свадьбы: <code>{format_date(married_at)}</code>",
        f"⏳ Вместе: <b>{format_duration_ru(duration)}</b>",
    ]
    if next_tier is not None:
        lines.append(
            f"🎯 До статуса «{next_tier.emoji} {esc(next_tier.title)}»: "
            f"<b>{days_left} дн.</b>"
        )
    else:
        lines.append("🏆 <b>Достигнут высший статус брака проекта SchoolVips!</b>")
    return "\n".join(lines)


def _build_marriages_list_view(
    marriages: list[dict], chat_id: int, filter_key: str = "all", page: int = 0
) -> tuple[str, InlineKeyboardMarkup]:
    now = int(time.time())
    enriched: list[tuple[dict, str, str, int]] = []  # (row, tier_key, tier_label, duration)

    counts = {"all": len(marriages), "regular": 0, "strong": 0, "golden": 0, "best_sv": 0}
    for m in marriages:
        dur = max(0, now - int(m["married_at"]))
        tier = get_marriage_tier(dur)
        counts[tier.key] = counts.get(tier.key, 0) + 1
        enriched.append((m, tier.key, f"{tier.emoji} {tier.title}", dur))

    filtered = enriched if filter_key == "all" else [x for x in enriched if x[1] == filter_key]
    total_pages = max(1, (len(filtered) + MARRIAGES_PER_PAGE - 1) // MARRIAGES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    chunk = filtered[page * MARRIAGES_PER_PAGE : (page + 1) * MARRIAGES_PER_PAGE]

    filter_titles = {
        "all": "Все браки",
        "regular": "💍 Обычный брак (до 3 мес.)",
        "strong": "💞 Крепкий брак (от 3 мес.)",
        "golden": "💛 Золотой брак (от 6 мес.)",
        "best_sv": "👑 Лучший брак SV (от 12 мес.+)",
    }

    lines = [
        f"💍 <b>Список браков беседы — {filter_titles.get(filter_key, 'Все браки')}</b>\n"
    ]

    if not chunk:
        lines.append("<i>В этой категории пока нет браков.</i>")
    else:
        start_num = page * MARRIAGES_PER_PAGE + 1
        for idx, (m, _tkey, tlabel, dur) in enumerate(chunk, start=start_num):
            u1 = user_mention(int(m["user1_id"]), m["user1_name"])
            u2 = user_mention(int(m["user2_id"]), m["user2_name"])
            lines.append(
                f"{idx}. {u1} ❤️ {u2}\n"
                f"   └ {tlabel} • <code>{format_duration_ru(dur, compact=True)}</code>"
            )

    lines.append(
        "\n📊 <b>Категории браков:</b>\n"
        "• 💍 Обычный брак — до 3 мес.\n"
        "• 💞 Крепкий брак — от 3 мес.\n"
        "• 💛 Золотой брак — от 6 мес.\n"
        "• 👑 Лучший брак SV — от 12 мес. и более"
    )
    if total_pages > 1:
        lines.append(f"\nСтраница {page + 1} из {total_pages}")

    def _btn(label: str, key: str) -> InlineKeyboardButton:
        prefix = "• " if filter_key == key else ""
        return InlineKeyboardButton(
            text=f"{prefix}{label} ({counts.get(key, 0)})",
            callback_data=f"mlist:{chat_id}:{key}:0",
        )

    kb_rows: list[list[InlineKeyboardButton]] = [
        [_btn("Все", "all"), _btn("💍 Обычный", "regular")],
        [_btn("💞 Крепкий", "strong"), _btn("💛 Золотой", "golden")],
        [_btn("👑 Лучший SV", "best_sv")],
    ]

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(
                    text="◀️ Назад", callback_data=f"mlist:{chat_id}:{filter_key}:{page - 1}"
                )
            )
        if page + 1 < total_pages:
            nav.append(
                InlineKeyboardButton(
                    text="Вперёд ▶️", callback_data=f"mlist:{chat_id}:{filter_key}:{page + 1}"
                )
            )
        if nav:
            kb_rows.append(nav)

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("браки", "список браков"),
)
async def cmd_marriages_list(message: Message, db: Database) -> None:
    """Открыть список браков с разбивкой по категориям."""
    chat = await db.ensure_chat(message.chat.id)
    if not chat["marriages_enabled"]:
        await message.reply("ℹ️ Система браков временно отключена владельцем беседы.")
        return

    marriages = await db.list_marriages(message.chat.id)
    text, kb = _build_marriages_list_view(marriages, message.chat.id, filter_key="all", page=0)
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("mlist:"))
async def cb_marriages_list(callback: CallbackQuery, db: Database) -> None:
    if not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        return
    chat_id = int(parts[1])
    filter_key = parts[2]
    page = int(parts[3])

    marriages = await db.list_marriages(chat_id)
    text, kb = _build_marriages_list_view(marriages, chat_id, filter_key=filter_key, page=page)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("мой брак", "статус брака"),
)
async def cmd_my_marriage(message: Message, db: Database) -> None:
    """Показать информацию о своём браке."""
    if not message.from_user:
        return
    marriage = await db.get_marriage(message.chat.id, message.from_user.id)
    if not marriage:
        await message.reply(
            "💔 Вы пока не состоите в браке.\n"
            "Чтобы сделать предложение, ответьте на сообщение участника командой <code>!брак</code>!"
        )
        return
    await message.reply(_format_marriage_card(marriage))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("брак", "пожениться", "предложение"),
)
async def cmd_propose_marriage(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Сделать предложение руки и сердца или посмотреть статус своего брака."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["marriages_enabled"]:
        await message.reply("ℹ️ Система браков временно отключена владельцем беседы.")
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)

    # Если цель не указана — показываем собственный брак или инструкцию
    if not target:
        existing = await db.get_marriage(message.chat.id, message.from_user.id)
        if existing:
            await message.reply(_format_marriage_card(existing))
        else:
            await message.reply(
                "💍 Чтобы сделать предложение, ответьте на сообщение участника или укажите <code>@username</code>:\n"
                "<code>!брак @username</code>\n\n"
                "Список всех пар: <code>!браки</code>"
            )
        return

    if target.user_id == message.from_user.id:
        await message.reply("😄 Жениться на самом себе нельзя!")
        return

    if target.user_id == bot.id:
        await message.reply("🤖 Спасибо за симпатию, но я женат на работе в SchoolVips!")
        return

    # Проверяем, не бот ли цель (если ответом)
    if message.reply_to_message and message.reply_to_message.from_user:
        if message.reply_to_message.from_user.is_bot:
            await message.reply("🤖 С ботами браки не регистрируются.")
            return

    if await db.get_marriage(message.chat.id, message.from_user.id):
        await message.reply(
            "❌ Вы уже состоите в браке! Сначала оформите развод (<code>!развод</code>)."
        )
        return

    if await db.get_marriage(message.chat.id, target.user_id):
        await message.reply(
            f"❌ {user_mention(target.user_id, target.full_name)} уже состоит в браке!"
        )
        return

    _cleanup_proposals()
    pid = secrets.token_hex(4)
    _PROPOSALS[pid] = MarriageProposal(
        proposal_id=pid,
        chat_id=message.chat.id,
        proposer_id=message.from_user.id,
        proposer_name=message.from_user.full_name,
        target_id=target.user_id,
        target_name=target.full_name,
        created_at=time.monotonic(),
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💍 Принять", callback_data=f"mprop:yes:{pid}"),
                InlineKeyboardButton(text="💔 Отказаться", callback_data=f"mprop:no:{pid}"),
            ]
        ]
    )

    await message.reply(
        f"💐 <b>Предложение руки и сердца!</b>\n\n"
        f"{user_mention(message.from_user.id, message.from_user.full_name)} предлагает "
        f"{user_mention(target.user_id, target.full_name)} вступить в брак!\n\n"
        f"<i>У вас есть 5 минут, чтобы дать ответ.</i>",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("mprop:"))
async def cb_marriage_proposal(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    decision, pid = parts[1], parts[2]

    _cleanup_proposals()
    proposal = _PROPOSALS.get(pid)
    if not proposal:
        await callback.answer("⌛ Срок действия предложения истёк.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    uid = callback.from_user.id
    if decision == "no" and uid == proposal.proposer_id:
        _PROPOSALS.pop(pid, None)
        await callback.message.edit_text(
            f"❌ {user_mention(proposal.proposer_id, proposal.proposer_name)} отозвал(а) предложение."
        )
        await callback.answer("Предложение отозвано.")
        return

    if uid != proposal.target_id:
        await callback.answer("❌ Это предложение адресовано другому участнику!", show_alert=True)
        return

    _PROPOSALS.pop(pid, None)
    if decision == "no":
        await callback.message.edit_text(
            f"💔 {user_mention(proposal.target_id, proposal.target_name)} отклонил(а) предложение "
            f"от {user_mention(proposal.proposer_id, proposal.proposer_name)}."
        )
        await callback.answer("Вы отказались.")
        return

    # Принятие предложения
    marriage = await db.create_marriage(proposal.chat_id, proposal.proposer_id, proposal.target_id)
    if not marriage:
        await callback.message.edit_text(
            "❌ Не удалось зарегистрировать брак (возможно, один из участников уже вступил в другой брак)."
        )
        await callback.answer()
        return

    await callback.message.edit_text(
        f"🎉 <b>Горько! В беседе SchoolVips новая пара!</b>\n\n"
        f"💍 {user_mention(proposal.proposer_id, proposal.proposer_name)} и "
        f"{user_mention(proposal.target_id, proposal.target_name)} теперь официально в браке!\n"
        f"🏷 Категория: <b>💍 Обычный брак</b>\n\n"
        f"<i>Проверить свой брак: <code>!мой брак</code> • Все пары: <code>!браки</code></i>"
    )
    await callback.answer("💍 Поздравляем со свадьбой!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("развод", "развестись"),
)
async def cmd_divorce(message: Message, db: Database) -> None:
    """Расторгнуть текущий брак (с подтверждением)."""
    if not message.from_user:
        return
    marriage = await db.get_marriage(message.chat.id, message.from_user.id)
    if not marriage:
        await message.reply("ℹ️ Вы и так не состоите в браке.")
        return

    uid = message.from_user.id
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💔 Подтвердить развод",
                    callback_data=f"mdiv:yes:{message.chat.id}:{uid}",
                ),
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=f"mdiv:no:{message.chat.id}:{uid}",
                ),
            ]
        ]
    )
    await message.reply(
        "⚠️ Вы действительно хотите расторгнуть брак? Весь накопленный стаж брака будет потерян!",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("mdiv:"))
async def cb_divorce_confirm(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        return
    decision, chat_id, owner_uid = parts[1], int(parts[2]), int(parts[3])

    if callback.from_user.id != owner_uid:
        await callback.answer("❌ Подтвердить развод может только инициатор.", show_alert=True)
        return

    if decision == "no":
        await callback.message.edit_text("💖 Развод отменён — любовь победила!")
        await callback.answer("Отменено.")
        return

    marriage = await db.get_marriage(chat_id, owner_uid)
    if not marriage:
        await callback.message.edit_text("ℹ️ Брак уже был расторгнут.")
        await callback.answer()
        return

    await db.delete_marriage(chat_id, owner_uid)
    u1 = user_mention(int(marriage["user1_id"]), marriage["user1_name"])
    u2 = user_mention(int(marriage["user2_id"]), marriage["user2_name"])
    await callback.message.edit_text(
        f"💔 Брак между {u1} и {u2} официально расторгнут."
    )
    await callback.answer("Брак расторгнут.")
