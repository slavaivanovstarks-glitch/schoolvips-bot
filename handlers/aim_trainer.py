"""Игра «CS 1.6 Aim-Тир» (!тир, !топ тира) — соло-рекорд, дуэль 1 на 1 и турнир беседы в Mini App."""

from __future__ import annotations

import asyncio
import logging
import random
import secrets
import time
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    User,
    WebAppInfo,
)

from config import Config
from database.db import Database
from services.aim_web import (
    AIM_ROUND_SECONDS,
    AimResult,
    AimSession,
    register_aim_session,
    unregister_aim_room,
)
from services.permissions import has_permission
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.formatting import esc, user_mention

logger = logging.getLogger(__name__)
router = Router(name="aim_trainer")

AIM_MAX_PLAYERS = 12
AIM_LOBBY_SECONDS = 45
AIM_PLAY_WINDOW_SECONDS = 85  # 30с раунд + запас на открытие Mini App


@dataclass
class AimRoom:
    room_id: str
    chat_id: int
    initiator_id: int
    phase: str = "lobby"  # lobby | playing | finished
    players: dict[int, str] = field(default_factory=dict)
    target_duel_id: int | None = None
    lobby_msg_id: int | None = None
    lobby_start_event: asyncio.Event = field(default_factory=asyncio.Event)

    seed: int = 0
    results: dict[int, AimResult] = field(default_factory=dict)
    status_msg_id: int | None = None
    all_done_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None


_ACTIVE_AIM: dict[int, AimRoom] = {}


def _cleanup_aim(room: AimRoom) -> None:
    room.phase = "finished"
    if _ACTIVE_AIM.get(room.chat_id) is room:
        _ACTIVE_AIM.pop(room.chat_id, None)
    unregister_aim_room(room.room_id)
    if room.task and not room.task.done() and room.task is not asyncio.current_task():
        room.task.cancel()


async def _display_name(db: Database, chat_id: int, user: User) -> str:
    m = await db.get_member_with_user(chat_id, user.id)
    nick = (m.get("nickname") or "").strip()
    return nick or user.full_name or f"ID {user.id}"


def _lobby_text(room: AimRoom) -> str:
    p_lines = [
        f"{i}. {user_mention(uid, name)}"
        for i, (uid, name) in enumerate(room.players.items(), start=1)
    ]
    p_block = "\n".join(p_lines) if p_lines else "<i>Пока никого нет...</i>"
    return (
        f"🎯 <b>CS 1.6 AIM-ТИР — ТУРНИР НА РЕАКЦИЮ!</b> 🔫\n\n"
        f"• Раунд <b>{AIM_ROUND_SECONDS} сек.</b> в встроенном 2D-тире Mini App!\n"
        f"• У всех стрелков <b>одинаковая последовательность мишеней</b> — 100% честная битва!\n"
        f"• 💀 В центр = Headshot (+150) • ⚡ Золотая (+250) • 🙅 Заложник (-200)!\n"
        f"• 🎉 <i>Игра на интерес и славу (таблица рекордов <code>!топ тира</code>, без SV и XP).</i>\n\n"
        f"👥 <b>Стрелки ({len(room.players)}/{AIM_MAX_PLAYERS}):</b>\n"
        f"{p_block}\n\n"
        f"⏳ <i>Набор: {AIM_LOBBY_SECONDS} сек. (можно начать соло или с компанией кнопкой ниже!).</i>"
    )


def _lobby_kb(room: AimRoom, bot_username: str | None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="🎯 Участвовать", callback_data=f"aim:join:{room.room_id}"),
            InlineKeyboardButton(text="🚪 Выйти", callback_data=f"aim:leave:{room.room_id}"),
        ]
    ]
    if bot_username:
        rows.append([
            InlineKeyboardButton(
                text="📩 Открыть ЛС бота и войти",
                url=f"https://t.me/{bot_username}?start=aim_{room.chat_id}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="▶️ Начать стрельбу!", callback_data=f"aim:start:{room.room_id}"),
        InlineKeyboardButton(text="🛑 Отмена", callback_data=f"aim:cancel:{room.room_id}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _refresh_lobby(bot: Bot, room: AimRoom) -> None:
    if not room.lobby_msg_id or room.phase != "lobby":
        return
    try:
        me = await bot.get_me()
        await bot.edit_message_text(
            chat_id=room.chat_id,
            message_id=room.lobby_msg_id,
            text=_lobby_text(room),
            reply_markup=_lobby_kb(room, me.username),
        )
    except TelegramAPIError:
        pass


def _playing_status_text(room: AimRoom) -> str:
    lines = [
        "🎯 <b>CS 1.6 AIM-ТИР — ИДЁТ СТРЕЛЬБА!</b> 🔫\n",
        "📩 Откройте <b>ЛС с ботом</b> и нажмите кнопку запуска тира!\n",
        f"📊 <b>Отстрелялись ({len(room.results)}/{len(room.players)}):</b>",
    ]
    for uid, name in room.players.items():
        res = room.results.get(uid)
        if res:
            lines.append(f"  ✅ {esc(name)} — <b>{res.score}</b> очк. ({res.accuracy}% • 💀 {res.headshots} HS)")
        else:
            lines.append(f"  🎯 {esc(name)} — <i>стреляет...</i>")
    lines.append(f"\n⏳ <i>Окно сдачи результата: {AIM_PLAY_WINDOW_SECONDS} сек. (или сразу итоги, когда закончат все).</i>")
    return "\n".join(lines)


async def _refresh_playing_status(bot: Bot, room: AimRoom) -> None:
    if not room.status_msg_id or room.phase != "playing":
        return
    try:
        await bot.edit_message_text(
            chat_id=room.chat_id,
            message_id=room.status_msg_id,
            text=_playing_status_text(room),
        )
    except TelegramAPIError:
        pass


async def join_aim_from_deeplink(
    bot: Bot, db: Database, chat_id: int, user: User
) -> str:
    """Вход в турнир CS 1.6 Aim-Тир через /start aim_<chat_id>."""
    room = _ACTIVE_AIM.get(chat_id)
    if not room or room.phase != "lobby":
        return "ℹ️ Сейчас в этой беседе нет активного набора в CS 1.6 Aim-Тир."
    if user.id in room.players:
        return "✅ Вы уже в списке стрелков! Ждите старта в беседе."
    if len(room.players) >= AIM_MAX_PLAYERS:
        return f"❌ Набор уже заполнен (максимум {AIM_MAX_PLAYERS} игроков)."

    await db.upsert_user(user.id, user.username, user.first_name, user.last_name, user.full_name)
    await db.ensure_member(chat_id, user.id)
    room.players[user.id] = await _display_name(db, chat_id, user)
    await _refresh_lobby(bot, room)
    return "🎯 <b>Вы записались в CS 1.6 Aim-Тир!</b> Когда раунд начнётся, кнопка тира придёт прямо сюда в ЛС!"


async def _run_aim_room(bot: Bot, db: Database, config: Config, room: AimRoom) -> None:
    try:
        # 1. Набор участников
        try:
            await asyncio.wait_for(room.lobby_start_event.wait(), timeout=AIM_LOBBY_SECONDS)
        except asyncio.TimeoutError:
            pass

        if room.phase != "lobby":
            return

        if not room.players:
            try:
                await bot.send_message(
                    chat_id=room.chat_id,
                    text="🎯 <b>CS 1.6 Aim-Тир отменён:</b> никто не записался.",
                )
            except TelegramAPIError:
                pass
            return

        if room.lobby_msg_id:
            try:
                await bot.edit_message_reply_markup(
                    chat_id=room.chat_id, message_id=room.lobby_msg_id, reply_markup=None
                )
            except TelegramAPIError:
                pass

        # 2. Фаза стрельбы (единый seed для всех участников!)
        room.phase = "playing"
        room.seed = random.randint(1, 2_000_000_000)
        deadline_ts = time.time() + AIM_PLAY_WINDOW_SECONDS

        st_msg = await bot.send_message(
            chat_id=room.chat_id,
            text=_playing_status_text(room),
        )
        room.status_msg_id = st_msg.message_id

        for uid, uname in list(room.players.items()):
            tok = secrets.token_urlsafe(16)

            async def _on_aim_submit(res: AimResult, _r: AimRoom = room) -> bool:
                if _r.phase != "playing" or res.user_id in _r.results:
                    return False
                _r.results[res.user_id] = res
                await _refresh_playing_status(bot, _r)
                if len(_r.results) >= len(_r.players):
                    _r.all_done_event.set()
                return True

            register_aim_session(
                AimSession(
                    token=tok,
                    room_id=room.room_id,
                    chat_id=room.chat_id,
                    user_id=uid,
                    user_name=uname,
                    seed=room.seed,
                    deadline_ts=deadline_ts,
                    on_submit=_on_aim_submit,
                )
            )
            play_url = f"{config.webapp_url}/aim/play?token={tok}"
            kb = InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(
                        text=f"🎯 Открыть CS 1.6 Aim-Тир ({AIM_ROUND_SECONDS} сек)",
                        web_app=WebAppInfo(url=play_url),
                    )
                ]]
            )
            try:
                await bot.send_message(
                    chat_id=uid,
                    text=(
                        f"🎯 <b>CS 1.6 AIM-ТИР — НА ОГНЕВОЙ РУБЕЖ!</b> 🔫\n\n"
                        f"Нажмите кнопку ниже, чтобы начать <b>{AIM_ROUND_SECONDS}-секундный</b> раунд!\n"
                        f"<i>Целься в центр (💀 Headshot), лови ⚡ золотые мишени и не трогай 🙅 заложников!</i>"
                    ),
                    reply_markup=kb,
                )
            except TelegramAPIError as exc:
                logger.debug("Не удалось отправить кнопку Aim-Тира %s: %s", uid, exc)

        # Ждём результатов всех участников (или таймаута)
        try:
            await asyncio.wait_for(room.all_done_event.wait(), timeout=AIM_PLAY_WINDOW_SECONDS)
        except asyncio.TimeoutError:
            pass

        if room.phase != "playing":
            return

        unregister_aim_room(room.room_id)
        if not room.results:
            await bot.send_message(
                chat_id=room.chat_id,
                text="😴 <b>Время тира вышло!</b> Никто не успел сдать результат.",
            )
            return

        # 3. Подсчёт итогов и обновление рекордов беседы (чисто слава, без SV и XP!)
        prev_top = await db.get_top_aim_records(room.chat_id, limit=1)
        prev_chat_best = int(prev_top[0]["best_score"]) if prev_top else 0

        ranked = sorted(
            room.results.values(),
            key=lambda r: (r.score, r.accuracy, r.headshots),
            reverse=True,
        )

        new_records_by_uid: dict[int, bool] = {}
        for r in ranked:
            is_pb, _ = await db.upsert_aim_record(
                room.chat_id,
                r.user_id,
                r.score,
                r.accuracy,
                r.headshots,
                r.avg_reaction_ms,
                r.max_combo,
            )
            new_records_by_uid[r.user_id] = is_pb

        champ = ranked[0]
        broke_chat_record = champ.score > prev_chat_best and champ.score > 0
        record_banner = "\n🌟 <b>НОВЫЙ АБСОЛЮТНЫЙ РЕКОРД БЕСЕДЫ!</b> 🌟\n" if broke_chat_record else ""

        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = [
            f"🏆 <b>CS 1.6 AIM-ТИР — ИТОГИ СТРЕЛЬБЫ!</b> 🔫{record_banner}\n",
            f"👑 Чемпион раунда: {user_mention(champ.user_id, champ.user_name)} — <b>{champ.score}</b> очков!\n",
            "📊 <b>Таблица результатов:</b>",
        ]
        for pos, r in enumerate(ranked, start=1):
            badge = medals.get(pos, f"<b>{pos}.</b>")
            react_s = f"{r.avg_reaction_ms} мс" if r.avg_reaction_ms else "—"
            pb_tag = " 🆕" if new_records_by_uid.get(r.user_id) else ""
            host_s = f" • 🙅 {r.hostages_hit}" if r.hostages_hit > 0 else ""
            lines.append(
                f"{badge} <b>{esc(r.user_name)}</b> — <b>{r.score}</b> очк.{pb_tag}\n"
                f"   └ 🎯 {r.accuracy}% • 💀 {r.headshots} HS • ⚡ {react_s} • 🔥 x{r.max_combo}{host_s}"
            )

        lines.append("\n<i>Таблица рекордов беседы: <code>!топ тира</code> • Сыграть снова: <code>!тир</code></i>")
        await bot.send_message(chat_id=room.chat_id, text="\n".join(lines))

    except asyncio.CancelledError:
        return
    except Exception as exc:
        logger.exception("Ошибка в CS 1.6 Aim-Тире (чат %s): %s", room.chat_id, exc)
    finally:
        _cleanup_aim(room)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("топ тира", "рекорды тира", "топ аим"),
)
async def cmd_aim_top(message: Message, db: Database) -> None:
    """!топ тира — Зал славы лучших стрелков CS 1.6 Aim-Тира беседы."""
    rows = await db.get_top_aim_records(message.chat.id, limit=10)
    if not rows:
        await message.reply(
            "🎯 <b>Рекордов CS 1.6 Aim-Тира пока нет!</b>\n"
            "Станьте первым рекордсменом: <code>!тир</code>"
        )
        return

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🏆 <b>Зал славы — CS 1.6 Aim-Тир SchoolVips</b>\n"]
    for i, r in enumerate(rows, start=1):
        badge = medals.get(i, f"<b>{i}.</b>")
        name = (r.get("nickname") or r.get("full_name") or f"ID {r['user_id']}").strip()
        react_s = f"{r['best_reaction_ms']} мс" if r.get("best_reaction_ms") else "—"
        lines.append(
            f"{badge} <b>{esc(name)}</b> — <b>{r['best_score']}</b> очк. "
            f"(🎯 {r['best_accuracy']}% • 💀 {r['best_headshots']} HS • ⚡ {react_s} • 🔥 x{r['best_combo']})"
        )
    lines.append("\n<i>Побить рекорд: <code>!тир</code></i>")
    await message.reply("\n".join(lines))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("тир", "аим", "aim", "аим тир"),
)
async def cmd_start_aim(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!тир [@user] — запустить турнир или соло-тренировку в CS 1.6 Aim-Тире."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if not config.webapp_url or not config.webapp_url.startswith("https://"):
        await message.reply(
            "⚠️ Для игры «CS 1.6 Aim-Тир» должен быть настроен домен Mini App (`WEBAPP_URL`) на Bothost."
        )
        return

    if message.chat.id in _ACTIVE_AIM:
        await message.reply(
            "🎯 В беседе уже запущен CS 1.6 Aim-Тир! Остановить: <code>!стоп тир</code>."
        )
        return

    rid = secrets.token_hex(4)
    room = AimRoom(room_id=rid, chat_id=message.chat.id, initiator_id=message.from_user.id)
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if target and target.user_id != message.from_user.id:
        room.target_duel_id = target.user_id

    me = await bot.get_me()
    try:
        await bot.send_chat_action(chat_id=message.from_user.id, action="typing")
        room.players[message.from_user.id] = await _display_name(
            db, message.chat.id, message.from_user
        )
    except TelegramAPIError:
        pass

    _ACTIVE_AIM[message.chat.id] = room
    sent = await message.reply(_lobby_text(room), reply_markup=_lobby_kb(room, me.username))
    room.lobby_msg_id = sent.message_id
    room.task = asyncio.create_task(_run_aim_room(bot, db, config, room), name=f"aim_{message.chat.id}")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп тир", "отмена тир", "стоп аим"),
)
async def cmd_stop_aim(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    if not message.from_user:
        return
    room = _ACTIVE_AIM.get(message.chat.id)
    if not room:
        await message.reply("ℹ️ Сейчас в беседе нет активного раунда тира.")
        return
    uid = message.from_user.id
    allowed = uid == room.initiator_id or await has_permission(
        bot, db, config, message.chat.id, uid, "can_delete"
    )
    if not allowed:
        await message.reply("❌ Остановить тир может инициатор или администрация.")
        return
    _cleanup_aim(room)
    await message.reply("🛑 Раунд <b>CS 1.6 Aim-Тир</b> остановлен.")


@router.callback_query(F.data.startswith("aim:"))
async def cb_aim_actions(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, rid = parts[1], parts[2]
    chat_id = callback.message.chat.id
    room = _ACTIVE_AIM.get(chat_id)
    if not room or room.room_id != rid:
        await callback.answer("Этот турнир уже завершён.", show_alert=True)
        return
    uid = callback.from_user.id

    if action == "join":
        if room.phase != "lobby":
            await callback.answer("Стрельба уже идёт!", show_alert=True)
            return
        if uid in room.players:
            await callback.answer("Вы уже записаны ✅")
            return
        if len(room.players) >= AIM_MAX_PLAYERS:
            await callback.answer(f"Максимум {AIM_MAX_PLAYERS} стрелков.", show_alert=True)
            return
        try:
            await bot.send_chat_action(chat_id=uid, action="typing")
        except TelegramAPIError:
            await callback.answer(
                "Сначала откройте ЛС с ботом! Нажмите кнопку «📩 Открыть ЛС бота и войти» ниже.",
                show_alert=True,
            )
            return
        room.players[uid] = await _display_name(db, chat_id, callback.from_user)
        await _refresh_lobby(bot, room)
        await callback.answer("🎯 Вы записались в тир!")
        return

    if action == "leave":
        if room.phase != "lobby":
            await callback.answer("Раунд уже идёт!", show_alert=True)
            return
        room.players.pop(uid, None)
        await _refresh_lobby(bot, room)
        await callback.answer("Вы вышли из набора.")
        return

    if action == "start":
        if room.phase != "lobby":
            await callback.answer("Тир уже запущен!")
            return
        allowed = uid == room.initiator_id or await has_permission(
            bot, db, config, chat_id, uid, "can_delete"
        )
        if not allowed:
            await callback.answer("Начать досрочно может инициатор или админ.", show_alert=True)
            return
        if not room.players:
            await callback.answer("Сначала нажмите «🎯 Участвовать» (откройте ЛС бота)!", show_alert=True)
            return
        room.lobby_start_event.set()
        await callback.answer("🔫 Запускаем CS 1.6 Aim-Тир!")
        return

    if action == "cancel":
        allowed = uid == room.initiator_id or await has_permission(
            bot, db, config, chat_id, uid, "can_delete"
        )
        if not allowed:
            await callback.answer("Отменить может инициатор или админ.", show_alert=True)
            return
        _cleanup_aim(room)
        try:
            await callback.message.edit_text("🛑 Турнир «CS 1.6 Aim-Тир» отменён.")
        except TelegramBadRequest:
            pass
        await callback.answer("Отменено.")
