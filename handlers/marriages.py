"""Система браков (!брак, !мой брак, !развод, !браки с категориями SchoolVips)."""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.db import Database
from services.scheduler import apply_child_decay
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.constants import (
    CHILD_ACTION_COOLDOWN,
    CHILD_FEED_COST,
    WEDDING_NIGHT_COOLDOWN,
    get_marriage_tier,
    get_next_marriage_tier,
)
from utils.formatting import (
    esc,
    format_coins,
    format_date,
    format_duration_ru,
    progress_bar,
    user_mention,
)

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


def _format_marriage_card(marriage: dict, child: dict | None = None) -> str:
    now = int(time.time())
    married_at = int(marriage["married_at"])
    duration = max(0, now - married_at)
    tier = get_marriage_tier(duration)
    next_tier, days_left = get_next_marriage_tier(duration)

    u1 = user_mention(int(marriage["user1_id"]), marriage["user1_name"])
    u2 = user_mention(int(marriage["user2_id"]), marriage["user2_name"])
    nights = int(marriage.get("wedding_nights_count", 0))

    lines = [
        f"{tier.emoji} <b>Свидетельство о браке SchoolVips</b>\n",
        f"👩‍❤️‍👨 Пара: {u1} + {u2}",
        f"🏷 Статус: <b>{tier.emoji} {esc(tier.title)}</b>",
        f"📅 Дата свадьбы: <code>{format_date(married_at)}</code>",
        f"⏳ Вместе: <b>{format_duration_ru(duration)}</b>",
        f"🌙 Брачных ночей: <b>{nights}</b>",
    ]
    if child:
        c_emoji = "👦" if child["gender"] == "boy" else "👧"
        lines.append(
            f"👶 Ребёнок: {c_emoji} <b>{esc(child['name'])}</b> "
            f"(🍼 {child['satiety']}% • 🧸 {child['happiness']}%)"
        )
    if next_tier is not None:
        lines.append(
            f"🎯 До статуса «{next_tier.emoji} {esc(next_tier.title)}»: "
            f"<b>{days_left} дн.</b>"
        )
    else:
        lines.append("🏆 <b>Достигнут высший статус брака проекта SchoolVips!</b>")
    lines.append("\n<i>Команды пары: <code>!брачная ночь</code> • <code>!родить</code> • <code>!ребёнок</code></i>")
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
    child = await db.get_child_by_marriage(int(marriage["id"]))
    if child:
        child, died, _ = await apply_child_decay(db, child)
        if died:
            child = None
    await message.reply(_format_marriage_card(marriage, child=child))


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
            child = await db.get_child_by_marriage(int(existing["id"]))
            if child:
                child, died, _ = await apply_child_decay(db, child)
                if died:
                    child = None
            await message.reply(_format_marriage_card(existing, child=child))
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


# ==============================================================================
# Брачная ночь (!брачная ночь) и рождение / уход за ребёнком (!родить, !ребёнок)
# ==============================================================================
@dataclass
class SpouseRequest:
    req_id: str
    kind: str  # 'night' or 'birth'
    chat_id: int
    marriage_id: int
    initiator_id: int
    initiator_name: str
    spouse_id: int
    spouse_name: str
    extra: str = ""
    created_at: float = 0.0


_SPOUSE_REQUESTS: dict[str, SpouseRequest] = {}


def _cleanup_spouse_requests() -> None:
    now = time.monotonic()
    stale = [k for k, r in _SPOUSE_REQUESTS.items() if now - r.created_at > PROPOSAL_TTL_SECONDS]
    for k in stale:
        _SPOUSE_REQUESTS.pop(k, None)


def _get_spouse_info(marriage: dict, user_id: int) -> tuple[int, str]:
    if int(marriage["user1_id"]) == user_id:
        return int(marriage["user2_id"]), marriage["user2_name"] or f"ID {marriage['user2_id']}"
    return int(marriage["user1_id"]), marriage["user1_name"] or f"ID {marriage['user1_id']}"


def _render_child_card(child: dict, marriage: dict) -> tuple[str, InlineKeyboardMarkup]:
    gender_emoji = "👦" if child["gender"] == "boy" else "👧"
    gender_word = "Мальчик" if child["gender"] == "boy" else "Девочка"
    satiety = max(0, min(100, int(child["satiety"])))
    happiness = max(0, min(100, int(child["happiness"])))
    age_sec = max(0, int(time.time()) - int(child["born_at"]))

    if satiety <= 25 or happiness <= 25:
        mood = "🆘 <b>КРИТИЧЕСКОЕ СОСТОЯНИЕ! Срочно покормите и выгуляйте, иначе малыш погибнет!</b>"
    elif satiety <= 60 or happiness <= 60:
        mood = "😟 Малыш проголодался или хочет на прогулку."
    else:
        mood = "😊 Малыш сыт, весел и полон сил!"

    u1 = user_mention(int(marriage["user1_id"]), marriage["user1_name"])
    u2 = user_mention(int(marriage["user2_id"]), marriage["user2_name"])
    cid = int(child["id"])

    text = (
        f"👶 <b>Карточка ребёнка</b>\n\n"
        f"{gender_emoji} Имя: <b>{esc(child['name'])}</b> ({gender_word})\n"
        f"👩‍❤️‍👨 Родители: {u1} и {u2}\n"
        f"🎂 Возраст: <b>{format_duration_ru(age_sec)}</b>\n\n"
        f"🍼 Сытость: <code>[{progress_bar(satiety, 100, 10)}]</code> <b>{satiety}%</b>\n"
        f"🧸 Прогулка: <code>[{progress_bar(happiness, 100, 10)}]</code> <b>{happiness}%</b>\n\n"
        f"{mood}\n\n"
        f"<i>Сменить имя: <code>!имя ребёнка &lt;Имя&gt;</code> • "
        f"⚠️ Без еды и прогулок ребёнок умрёт и исчезнет!</i>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🍼 Покормить ({CHILD_FEED_COST} SV)",
                    callback_data=f"chld:feed:{cid}",
                ),
                InlineKeyboardButton(
                    text="🚶 Выгулять",
                    callback_data=f"chld:walk:{cid}",
                ),
            ],
            [
                InlineKeyboardButton(text="🔄 Обновить", callback_data=f"chld:ref:{cid}"),
            ],
        ]
    )
    return text, kb


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("брачная ночь", "ночь"),
)
async def cmd_wedding_night(message: Message, db: Database) -> None:
    """Провести брачную ночь со своим супругом/супругой (!брачная ночь)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["marriages_enabled"]:
        await message.reply("ℹ️ Система браков временно отключена владельцем беседы.")
        return

    marriage = await db.get_marriage(message.chat.id, message.from_user.id)
    if not marriage:
        await message.reply(
            "💔 Вы не состоите в браке! Сначала заключите брак командой <code>!брак</code>."
        )
        return

    now = int(time.time())
    last_night = int(marriage.get("last_wedding_night_at", 0))
    if last_night > 0 and (now - last_night) < WEDDING_NIGHT_COOLDOWN:
        rem = WEDDING_NIGHT_COOLDOWN - (now - last_night)
        await message.reply(
            f"🌙 Вы уже недавно проводили брачную ночь! Следующая будет доступна через "
            f"<b>{format_duration_ru(rem)}</b>."
        )
        return

    spouse_id, spouse_name = _get_spouse_info(marriage, message.from_user.id)
    _cleanup_spouse_requests()
    rid = secrets.token_hex(4)
    _SPOUSE_REQUESTS[rid] = SpouseRequest(
        req_id=rid,
        kind="night",
        chat_id=message.chat.id,
        marriage_id=int(marriage["id"]),
        initiator_id=message.from_user.id,
        initiator_name=message.from_user.full_name,
        spouse_id=spouse_id,
        spouse_name=spouse_name,
        created_at=time.monotonic(),
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🌙 Согласиться", callback_data=f"spreq:yes:{rid}"),
                InlineKeyboardButton(text="😴 Не сегодня", callback_data=f"spreq:no:{rid}"),
            ]
        ]
    )
    await message.reply(
        f"🌙 <b>Романтическое приглашение!</b>\n\n"
        f"{user_mention(message.from_user.id, message.from_user.full_name)} приглашает свою половинку "
        f"{user_mention(spouse_id, spouse_name)} провести <b>брачную ночь</b>! 🕯✨",
        reply_markup=kb,
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("родить", "родить ребёнка", "родить ребенка", "завести ребёнка", "завести ребенка"),
)
async def cmd_have_child(message: Message, cmd_args: str, db: Database) -> None:
    """Родить ребёнка в браке (!родить [имя])."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["marriages_enabled"]:
        await message.reply("ℹ️ Система браков временно отключена владельцем беседы.")
        return

    marriage = await db.get_marriage(message.chat.id, message.from_user.id)
    if not marriage:
        await message.reply(
            "💔 Чтобы родить ребёнка, нужно сначала вступить в брак (<code>!брак</code>)!"
        )
        return

    existing_child = await db.get_child_by_marriage(int(marriage["id"]))
    if existing_child:
        existing_child, died, _ = await apply_child_decay(db, existing_child)
        if not died:
            await message.reply(
                f"👶 У вашей пары уже есть ребёнок — <b>{esc(existing_child['name'])}</b>!\n"
                f"Позаботиться о нём можно командой <code>!ребёнок</code>."
            )
            return

    desired_name = cmd_args.strip().strip("\"'«»").strip()
    if desired_name and len(desired_name) > 30:
        await message.reply("❌ Имя ребёнка не должно быть длиннее 30 символов.")
        return

    spouse_id, spouse_name = _get_spouse_info(marriage, message.from_user.id)
    _cleanup_spouse_requests()
    rid = secrets.token_hex(4)
    _SPOUSE_REQUESTS[rid] = SpouseRequest(
        req_id=rid,
        kind="birth",
        chat_id=message.chat.id,
        marriage_id=int(marriage["id"]),
        initiator_id=message.from_user.id,
        initiator_name=message.from_user.full_name,
        spouse_id=spouse_id,
        spouse_name=spouse_name,
        extra=desired_name,
        created_at=time.monotonic(),
    )

    name_hint = f" и назвать его <b>{esc(desired_name)}</b>" if desired_name else ""
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="👶 Согласиться родить", callback_data=f"spreq:yes:{rid}"),
                InlineKeyboardButton(text="❌ Позже", callback_data=f"spreq:no:{rid}"),
            ]
        ]
    )
    await message.reply(
        f"🍼 <b>Пополнение в семье?</b>\n\n"
        f"{user_mention(message.from_user.id, message.from_user.full_name)} предлагает "
        f"{user_mention(spouse_id, spouse_name)} родить ребёнка{name_hint}!\n\n"
        f"<i>⚠️ Помните: малыша нужно регулярно кормить и выгуливать, иначе он не выживет!</i>",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("spreq:"))
async def cb_spouse_request(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    decision, rid = parts[1], parts[2]

    _cleanup_spouse_requests()
    req = _SPOUSE_REQUESTS.get(rid)
    if not req:
        await callback.answer("⌛ Время действия предложения истекло.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    uid = callback.from_user.id
    if decision == "no" and uid == req.initiator_id:
        _SPOUSE_REQUESTS.pop(rid, None)
        await callback.message.edit_text("❌ Предложение отменено инициатором.")
        await callback.answer("Отменено.")
        return

    if uid != req.spouse_id:
        await callback.answer("❌ Ответить на это предложение может только ваш супруг/супруга!", show_alert=True)
        return

    _SPOUSE_REQUESTS.pop(rid, None)
    u1_link = user_mention(req.initiator_id, req.initiator_name)
    u2_link = user_mention(req.spouse_id, req.spouse_name)

    if decision == "no":
        if req.kind == "night":
            await callback.message.edit_text(f"😴 {u2_link} сегодня устал(а) и отложил(а) брачную ночь.")
        else:
            await callback.message.edit_text(f"🍼 {u2_link} решил(а) пока подождать с рождением ребёнка.")
        await callback.answer("Отклонено.")
        return

    marriage = await db.get_marriage(req.chat_id, req.initiator_id)
    if not marriage or int(marriage["id"]) != req.marriage_id:
        await callback.message.edit_text("❌ Брак уже недействителен.")
        await callback.answer()
        return

    if req.kind == "night":
        nights = await db.record_wedding_night(req.marriage_id)
        await db.add_xp(req.chat_id, req.initiator_id, 3)
        await db.add_xp(req.chat_id, req.spouse_id, 3)
        await db.add_balance(req.chat_id, req.initiator_id, 50)
        await db.add_balance(req.chat_id, req.spouse_id, 50)
        await callback.message.edit_text(
            f"🌙✨ <b>Незабываемая брачная ночь!</b>\n\n"
            f"{u1_link} и {u2_link} провели волшебную ночь вместе! 💞\n"
            f"🎁 Бонус каждому супругу: <b>+3 XP</b> и <b>+{format_coins(50)}</b>!\n"
            f"🔥 Всего брачных ночей у пары: <b>{nights}</b>\n\n"
            f"<i>Теперь можно завести малыша командой <code>!родить</code>!</i>"
        )
        await callback.answer("🌙✨ Брачная ночь прошла чудесно!")
        return

    # Рождение ребёнка
    gender = random.choice(["boy", "girl"])
    default_name = "Малыш" if gender == "boy" else "Малышка"
    child_name = req.extra or default_name
    child = await db.create_child(req.chat_id, req.marriage_id, child_name, gender)
    if not child:
        await callback.message.edit_text("❌ У вашей пары уже есть ребёнок! Откройте <code>!ребёнок</code>.")
        await callback.answer()
        return

    card_text, card_kb = _render_child_card(child, marriage)
    g_label = "мальчик 👦" if gender == "boy" else "девочка 👧"
    await callback.message.edit_text(
        f"🎉👶 <b>Поздравляем! У пары {u1_link} и {u2_link} родился {g_label}!</b>\n"
        f"Задать или изменить имя: <code>!имя ребёнка &lt;Имя&gt;</code>\n\n"
        f"{card_text}",
        reply_markup=card_kb,
    )
    await callback.answer("🎉 Поздравляем с рождением ребёнка!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("имя ребёнка", "имя ребенка", "назвать ребёнка", "назвать ребенка"),
)
async def cmd_rename_child(message: Message, cmd_args: str, db: Database) -> None:
    """Задать или изменить имя ребёнка (!имя ребёнка <Имя>)."""
    if not message.from_user:
        return
    marriage = await db.get_marriage(message.chat.id, message.from_user.id)
    if not marriage:
        await message.reply("💔 Вы не состоите в браке.")
        return

    child = await db.get_child_by_marriage(int(marriage["id"]))
    if not child:
        await message.reply("👶 У вашей пары пока нет ребёнка. Завести: <code>!родить</code>.")
        return

    child, died, _ = await apply_child_decay(db, child)
    if died:
        await message.reply(
            f"🕯 К сожалению, ваш ребёнок <b>{esc(child['name'])}</b> не выжил без ухода и исчез..."
        )
        return

    new_name = cmd_args.strip().strip("\"'«»").strip()
    if not new_name or len(new_name) > 30:
        await message.reply("📝 Укажите имя ребёнка (от 1 до 30 символов): <code>!имя ребёнка Максим</code>")
        return

    await db.update_child(int(child["id"]), name=new_name)
    await message.reply(f"✅ Теперь вашего ребёнка зовут <b>{esc(new_name)}</b>! 👶")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ребёнок", "ребенок", "наш ребёнок", "наш ребенок", "малыш"),
)
async def cmd_child_card(message: Message, db: Database) -> None:
    """Показать карточку ребёнка и кнопки кормления / прогулки (!ребёнок)."""
    if not message.from_user:
        return
    marriage = await db.get_marriage(message.chat.id, message.from_user.id)
    if not marriage:
        await message.reply("💔 Вы не состоите в браке.")
        return

    child = await db.get_child_by_marriage(int(marriage["id"]))
    if not child:
        await message.reply(
            "👶 У вашей пары пока нет ребёнка.\n"
            "Завести малыша можно командой <code>!родить</code> (или <code>!родить Имя</code>)!"
        )
        return

    child, died, _ = await apply_child_decay(db, child)
    if died:
        await message.reply(
            f"🕯 <b>Увы!</b> Без еды и прогулок ваш ребёнок <b>{esc(child['name'])}</b> погиб и исчез...\n"
            f"<i>В следующий раз не забывайте заботиться о малыше вовремя!</i>"
        )
        return

    text, kb = _render_child_card(child, marriage)
    await message.reply(text, reply_markup=kb)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("покормить ребёнка", "покормить ребенка", "кормить ребёнка", "кормить ребенка"),
)
async def cmd_feed_child_text(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    res_msg = await _perform_child_action(db, message.chat.id, message.from_user.id, "feed")
    await message.reply(res_msg)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("выгулять ребёнка", "выгулять ребенка", "погулять с ребёнком", "погулять с ребенком"),
)
async def cmd_walk_child_text(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    res_msg = await _perform_child_action(db, message.chat.id, message.from_user.id, "walk")
    await message.reply(res_msg)


async def _perform_child_action(
    db: Database, chat_id: int, user_id: int, action: str
) -> str:
    marriage = await db.get_marriage(chat_id, user_id)
    if not marriage:
        return "💔 Вы не состоите в браке."
    child = await db.get_child_by_marriage(int(marriage["id"]))
    if not child:
        return "👶 У вашей пары пока нет ребёнка (<code>!родить</code>)."
    child, died, _ = await apply_child_decay(db, child)
    if died:
        return f"🕯 К сожалению, ваш ребёнок <b>{esc(child['name'])}</b> погиб без ухода и исчез..."

    now = int(time.time())
    if action == "feed":
        last_fed = int(child["last_fed_at"])
        if int(child["satiety"]) >= 95 and (now - last_fed) < CHILD_ACTION_COOLDOWN:
            rem = CHILD_ACTION_COOLDOWN - (now - last_fed)
            return f"🍼 Малыш уже сыт! Покормить снова можно через <b>{format_duration_ru(rem, compact=True)}</b>."
        mem = await db.ensure_member(chat_id, user_id)
        if int(mem["balance"]) < CHILD_FEED_COST:
            return f"❌ Нужно <b>{format_coins(CHILD_FEED_COST)}</b> на еду для малыша!"
        await db.add_balance(chat_id, user_id, -CHILD_FEED_COST)
        warn_flag = 0 if int(child["happiness"]) > 25 else int(child.get("warned_low", 0))
        await db.update_child(
            int(child["id"]), satiety=100, last_fed_at=now, warned_low=warn_flag
        )
        return f"🍼 Вы вкусно покормили <b>{esc(child['name'])}</b>! Сытость: <b>100%</b> (-{CHILD_FEED_COST} SV)."

    last_walk = int(child["last_walk_at"])
    if int(child["happiness"]) >= 95 and (now - last_walk) < CHILD_ACTION_COOLDOWN:
        rem = CHILD_ACTION_COOLDOWN - (now - last_walk)
        return f"🧸 Малыш только вернулся с прогулки! Погулять снова через <b>{format_duration_ru(rem, compact=True)}</b>."
    warn_flag = 0 if int(child["satiety"]) > 25 else int(child.get("warned_low", 0))
    await db.update_child(
        int(child["id"]), happiness=100, last_walk_at=now, warned_low=warn_flag
    )
    await db.add_xp(chat_id, user_id, 1)
    return f"🚶 Вы отлично погуляли с <b>{esc(child['name'])}</b>! Прогулка: <b>100%</b> (<b>+1 XP</b> родителю)."


@router.callback_query(F.data.startswith("chld:"))
async def cb_child_care(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, child_id = parts[1], int(parts[2])
    chat_id = callback.message.chat.id
    uid = callback.from_user.id

    marriage = await db.get_marriage(chat_id, uid)
    if not marriage:
        await callback.answer("❌ Заботиться о ребёнке могут только его родители!", show_alert=True)
        return
    child = await db.get_child_by_marriage(int(marriage["id"]))
    if not child or int(child["id"]) != child_id:
        await callback.answer("❌ Это не ваш ребёнок или карточка устарела.", show_alert=True)
        return

    child, died, _ = await apply_child_decay(db, child)
    if died:
        try:
            await callback.message.edit_text(
                f"🕯 К сожалению, ваш ребёнок <b>{esc(child['name'])}</b> погиб без ухода и исчез..."
            )
        except TelegramBadRequest:
            pass
        await callback.answer("🕯 Ребёнок не выжил...", show_alert=True)
        return

    if action in ("feed", "walk"):
        msg_text = await _perform_child_action(db, chat_id, uid, action)
        updated = await db.get_child_by_marriage(int(marriage["id"]))
        if updated:
            card_text, card_kb = _render_child_card(updated, marriage)
            try:
                await callback.message.edit_text(card_text, reply_markup=card_kb)
            except TelegramBadRequest:
                pass
        # Убираем HTML-теги из всплывающего уведомления
        plain = msg_text.replace("<b>", "").replace("</b>", "").replace("<code>", "").replace("</code>", "")
        await callback.answer(plain[:190], show_alert=True)
        return

    # action == "ref"
    card_text, card_kb = _render_child_card(child, marriage)
    try:
        await callback.message.edit_text(card_text, reply_markup=card_kb)
    except TelegramBadRequest:
        pass
    await callback.answer("Обновлено ✅")
