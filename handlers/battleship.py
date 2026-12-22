"""Игра «Морской бой 1 на 1» (!морской бой) — полноценное поле 10×10 в Telegram Mini App."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass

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
from services.battleship_web import (
    BattleshipMatch,
    BattleshipPlayer,
    register_battleship_match,
    unregister_battleship_match,
)
from services.permissions import has_permission
from services.target_resolver import resolve_target_user
from utils.command_filter import PrefixCommand
from utils.formatting import esc, format_duration_ru, user_mention

logger = logging.getLogger(__name__)
router = Router(name="battleship")

BS_INVITE_TTL = 180
BS_SETUP_TIMEOUT = 150
BS_TURN_TIMEOUT = 90
BS_MAX_DURATION = 720


@dataclass
class BattleshipLobby:
    chat_id: int
    match_id: str
    p1_id: int
    p1_name: str
    target_id: int | None
    target_name: str | None
    invite_msg_id: int | None = None
    match: BattleshipMatch | None = None
    task: asyncio.Task | None = None


_ACTIVE_BS: dict[int, BattleshipLobby] = {}


def _cleanup_bs(lobby: BattleshipLobby) -> None:
    if _ACTIVE_BS.get(lobby.chat_id) is lobby:
        _ACTIVE_BS.pop(lobby.chat_id, None)
    if lobby.match:
        unregister_battleship_match(lobby.match.match_id)
    if lobby.task and not lobby.task.done() and lobby.task is not asyncio.current_task():
        lobby.task.cancel()


async def _display_name(db: Database, chat_id: int, user: User) -> str:
    m = await db.get_member_with_user(chat_id, user.id)
    nick = (m.get("nickname") or "").strip()
    return nick or user.full_name or f"ID {user.id}"


async def _announce_bs_finish(bot: Bot, lobby: BattleshipLobby, match: BattleshipMatch) -> None:
    """Красиво объявить победителя и статистику морского боя в беседе (без SV и XP!)."""
    try:
        if match.winner_idx is None:
            await bot.send_message(
                chat_id=match.chat_id,
                text="⚓ <b>Морской бой завершён вничью (время вышло).</b>",
            )
            return

        win_p = match.players[match.winner_idx]
        lose_p = match.players[1 - match.winner_idx]

        def _acc(p: BattleshipPlayer) -> int:
            return int(round((p.hits_landed / p.shots_fired) * 100)) if p.shots_fired > 0 else 0

        dur_sec = max(1, int(time.time() - (match.started_at or match.created_at)))
        await bot.send_message(
            chat_id=match.chat_id,
            text=(
                f"🏆 <b>МОРСКОЙ БОЙ — ПОБЕДИТЕЛЬ!</b> 🚢\n\n"
                f"🥇 Адмирал-победитель: {user_mention(win_p.user_id, win_p.name)}\n"
                f"🥈 Соперник: {user_mention(lose_p.user_id, lose_p.name)}\n"
                f"📌 Итог: <i>{esc(match.finish_reason)}</i>\n\n"
                f"📊 <b>Статистика сражения ({format_duration_ru(dur_sec, compact=True)}):</b>\n"
                f"• {esc(win_p.name)}: потопил <b>{win_p.ships_sunk}/10</b> • выстрелов <b>{win_p.shots_fired}</b> (точн. <b>{_acc(win_p)}%</b>)\n"
                f"• {esc(lose_p.name)}: потопил <b>{lose_p.ships_sunk}/10</b> • выстрелов <b>{lose_p.shots_fired}</b> (точн. <b>{_acc(lose_p)}%</b>)\n\n"
                f"<i>Игра на интерес — без монет и опыта! Реванш: <code>!морской бой</code></i>"
            ),
        )
    except TelegramAPIError:
        pass
    finally:
        # Оставляем токены на 20 сек, чтобы оба Mini App успели отобразить экран победы!
        await asyncio.sleep(20.0)
        _cleanup_bs(lobby)


async def _monitor_bs_match(bot: Bot, lobby: BattleshipLobby, match: BattleshipMatch) -> None:
    """Контроль таймаутов расстановки и ходов, чтобы бой никогда не завис."""
    try:
        while match.phase != "finished":
            await asyncio.sleep(5.0)
            now = time.time()
            if match.phase == "setup" and (now - match.created_at) > BS_SETUP_TIMEOUT:
                r0, r1 = match.players[0].ready, match.players[1].ready
                match.phase = "finished"
                if r0 and not r1:
                    match.winner_idx = 0
                    match.finish_reason = f"{match.players[1].name} не успел расставить корабли."
                elif r1 and not r0:
                    match.winner_idx = 1
                    match.finish_reason = f"{match.players[0].name} не успел расставить корабли."
                else:
                    match.winner_idx = None
                    match.finish_reason = "Оба игрока не успели расставить флот."
                if not match.finish_notified:
                    match.finish_notified = True
                    await _announce_bs_finish(bot, lobby, match)
                return

            if match.phase == "battle":
                if (now - match.last_move_at) > BS_TURN_TIMEOUT:
                    afk_idx = match.turn_idx
                    match.phase = "finished"
                    match.winner_idx = 1 - afk_idx
                    match.finish_reason = f"{match.players[afk_idx].name} не сделал ход за {BS_TURN_TIMEOUT} сек."
                    if not match.finish_notified:
                        match.finish_notified = True
                        await _announce_bs_finish(bot, lobby, match)
                    return
                if match.started_at and (now - match.started_at) > BS_MAX_DURATION:
                    match.phase = "finished"
                    s0, s1 = match.players[0].ships_sunk, match.players[1].ships_sunk
                    match.winner_idx = 0 if s0 > s1 else (1 if s1 > s0 else None)
                    match.finish_reason = "Время боя вышло (победа по потопленным кораблям)."
                    if not match.finish_notified:
                        match.finish_notified = True
                        await _announce_bs_finish(bot, lobby, match)
                    return
    except asyncio.CancelledError:
        return


async def _start_battleship_duel(
    bot: Bot, config: Config, lobby: BattleshipLobby, p2_id: int, p2_name: str
) -> tuple[bool, str]:
    tok1 = secrets.token_urlsafe(16)
    tok2 = secrets.token_urlsafe(16)

    async def _on_finish_cb(m: BattleshipMatch) -> None:
        asyncio.create_task(_announce_bs_finish(bot, lobby, m))

    match = BattleshipMatch(
        match_id=lobby.match_id,
        chat_id=lobby.chat_id,
        players=[
            BattleshipPlayer(user_id=lobby.p1_id, name=lobby.p1_name, token=tok1),
            BattleshipPlayer(user_id=p2_id, name=p2_name, token=tok2),
        ],
        on_finish=_on_finish_cb,
    )
    lobby.match = match
    register_battleship_match(match)

    # Отправляем обоим игрокам в ЛС персональную кнопку Mini App 10×10!
    for p, enemy in ((match.players[0], match.players[1]), (match.players[1], match.players[0])):
        url = f"{config.webapp_url}/bs/play?token={p.token}"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(
                    text="🚢 Открыть поле Морского боя (10×10)",
                    web_app=WebAppInfo(url=url),
                )
            ]]
        )
        try:
            await bot.send_message(
                chat_id=p.user_id,
                text=(
                    f"🚢 <b>МОРСКОЙ БОЙ 10×10 — НАЧАЛО!</b>\n\n"
                    f"⚔️ Ваш соперник: <b>{esc(enemy.name)}</b>\n\n"
                    f"Нажмите кнопку ниже, чтобы расставить 10 кораблей и начать морское сражение прямо внутри Telegram!"
                ),
                reply_markup=kb,
            )
        except TelegramAPIError:
            _cleanup_bs(lobby)
            return False, f"❌ Не удалось отправить поле боя в ЛС игроку <b>{esc(p.name)}</b>! Сначала откройте ЛС с ботом (/start)."

    if lobby.invite_msg_id:
        try:
            await bot.edit_message_text(
                chat_id=lobby.chat_id,
                message_id=lobby.invite_msg_id,
                text=(
                    f"🚢 <b>МОРСКОЙ БОЙ 10×10 НАЧАЛСЯ!</b> ⚓\n\n"
                    f"⚔️ {user_mention(lobby.p1_id, lobby.p1_name)} 🆚 {user_mention(p2_id, p2_name)}\n\n"
                    f"📩 Поля боя отправлены обоим капитанам в <b>личные сообщения</b>!\n"
                    f"<i>Когда битва закончится, итоги и статистика появятся прямо здесь.</i>"
                ),
                reply_markup=None,
            )
        except TelegramAPIError:
            pass

    if lobby.task and not lobby.task.done():
        lobby.task.cancel()
    lobby.task = asyncio.create_task(_monitor_bs_match(bot, lobby, match), name=f"bs_{lobby.chat_id}")
    return True, "✅ Бой начался! Нажмите кнопку выше, чтобы расставить корабли."


async def join_bs_from_deeplink(
    bot: Bot, db: Database, config: Config, chat_id: int, user: User
) -> str:
    """Принять вызов в Морской бой через /start bs_<chat_id>."""
    lobby = _ACTIVE_BS.get(chat_id)
    if not lobby or lobby.match is not None:
        return "ℹ️ Сейчас в этой беседе нет открытого вызова на Морской бой."
    if user.id == lobby.p1_id:
        return "✅ ЛС подключено! Теперь ждём, пока соперник примет ваш вызов в беседе."
    if lobby.target_id is not None and user.id != lobby.target_id:
        return "❌ Этот вызов был адресован другому игроку."

    await db.upsert_user(user.id, user.username, user.first_name, user.last_name, user.full_name)
    await db.ensure_member(chat_id, user.id)
    p2_name = await _display_name(db, chat_id, user)
    ok, msg = await _start_battleship_duel(bot, config, lobby, user.id, p2_name)
    return msg


async def _invite_expire_worker(bot: Bot, lobby: BattleshipLobby) -> None:
    try:
        await asyncio.sleep(BS_INVITE_TTL)
        if lobby.match is None and _ACTIVE_BS.get(lobby.chat_id) is lobby:
            _cleanup_bs(lobby)
            if lobby.invite_msg_id:
                try:
                    await bot.edit_message_text(
                        chat_id=lobby.chat_id,
                        message_id=lobby.invite_msg_id,
                        text="⏳ Время ожидания соперника в <b>«Морской бой»</b> истекло.",
                        reply_markup=None,
                    )
                except TelegramAPIError:
                    pass
    except asyncio.CancelledError:
        return


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("морской бой", "морскойбой", "корабли", "battleship"),
)
async def cmd_start_battleship(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """!морской бой [@user] — бросить вызов на полноценный Морской бой 10×10 в Mini App."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if not config.webapp_url or not config.webapp_url.startswith("https://"):
        await message.reply(
            "⚠️ Для игры «Морской бой» должен быть включён домен Mini App (`WEBAPP_URL`) в настройках Bothost."
        )
        return

    if message.chat.id in _ACTIVE_BS:
        await message.reply(
            "🚢 В этой беседе уже идёт партия Морского боя! Отменить: <code>!стоп морской бой</code>."
        )
        return

    # Проверяем, может ли бот писать инициатору в ЛС
    me = await bot.get_me()
    try:
        await bot.send_chat_action(chat_id=message.from_user.id, action="typing")
    except TelegramAPIError:
        kb = (
            InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(
                        text="📩 Открыть ЛС бота (/start)",
                        url=f"https://t.me/{me.username}?start=bs_{message.chat.id}",
                    )
                ]]
            )
            if me.username
            else None
        )
        await message.reply(
            "📩 Чтобы играть в «Морской бой», бот должен прислать вам секретное поле 10×10 в ЛС!\n"
            "Откройте ЛС бота, нажмите <b>/start</b> и повторите <code>!морской бой</code>.",
            reply_markup=kb,
        )
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if target and target.user_id == message.from_user.id:
        await message.reply("😄 Нельзя играть в Морской бой с самим собой!")
        return

    p1_name = await _display_name(db, message.chat.id, message.from_user)
    mid = secrets.token_hex(4)
    lobby = BattleshipLobby(
        chat_id=message.chat.id,
        match_id=mid,
        p1_id=message.from_user.id,
        p1_name=p1_name,
        target_id=target.user_id if target else None,
        target_name=target.full_name if target else None,
    )
    _ACTIVE_BS[message.chat.id] = lobby

    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="⚓ Принять бой!", callback_data=f"bsg:acc:{mid}")]
    ]
    if me.username:
        rows.append([
            InlineKeyboardButton(
                text="📩 Открыть ЛС бота и принять бой",
                url=f"https://t.me/{me.username}?start=bs_{message.chat.id}",
            )
        ])
    rows.append([InlineKeyboardButton(text="🛑 Отменить вызов", callback_data=f"bsg:can:{mid}")])

    who_line = (
        f"🎯 Вызов брошен: {user_mention(target.user_id, target.full_name)}"
        if target
        else "🌍 <b>Открытый вызов</b> — любой желающий может принять бой!"
    )
    sent = await message.reply(
        f"🚢 <b>МОРСКОЙ БОЙ 10×10 — SchoolVips!</b> ⚓\n\n"
        f"👨‍✈️ Капитан: {user_mention(message.from_user.id, p1_name)}\n"
        f"{who_line}\n\n"
        f"• Классический флот (1×4, 2×3, 3×2, 4×1) и бой в реальном времени прямо в Telegram Mini App!\n"
        f"• 🎉 <i>Игра на интерес — без монет и опыта!</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    lobby.invite_msg_id = sent.message_id
    lobby.task = asyncio.create_task(_invite_expire_worker(bot, lobby))


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп морской бой", "отмена морской бой", "стоп корабли"),
)
async def cmd_stop_battleship(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    if not message.from_user:
        return
    lobby = _ACTIVE_BS.get(message.chat.id)
    if not lobby:
        await message.reply("ℹ️ В беседе нет активного Морского боя.")
        return
    uid = message.from_user.id
    is_part = uid == lobby.p1_id or (lobby.match is not None and any(p.user_id == uid for p in lobby.match.players))
    allowed = is_part or await has_permission(bot, db, config, message.chat.id, uid, "can_delete")
    if not allowed:
        await message.reply("❌ Остановить бой может только его участник или администрация.")
        return
    _cleanup_bs(lobby)
    await message.reply("🛑 Партия <b>«Морской бой»</b> остановлена.")


@router.callback_query(F.data.startswith("bsg:"))
async def cb_battleship_lobby(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    action, mid = parts[1], parts[2]
    chat_id = callback.message.chat.id
    lobby = _ACTIVE_BS.get(chat_id)
    if not lobby or lobby.match_id != mid:
        await callback.answer("Этот вызов уже неактуален.", show_alert=True)
        return
    uid = callback.from_user.id

    if action == "can":
        allowed = uid == lobby.p1_id or await has_permission(bot, db, config, chat_id, uid, "can_delete")
        if not allowed:
            await callback.answer("Отменить может только автор вызова или админ.", show_alert=True)
            return
        _cleanup_bs(lobby)
        try:
            await callback.message.edit_text("🛑 Вызов на «Морской бой» отменён.")
        except TelegramBadRequest:
            pass
        await callback.answer("Отменено.")
        return

    if action == "acc":
        if lobby.match is not None:
            await callback.answer("Бой уже идёт!", show_alert=True)
            return
        if uid == lobby.p1_id:
            await callback.answer("Нельзя принять свой собственный вызов!", show_alert=True)
            return
        if lobby.target_id is not None and uid != lobby.target_id:
            await callback.answer("Этот вызов адресован другому игроку!", show_alert=True)
            return

        try:
            await bot.send_chat_action(chat_id=uid, action="typing")
        except TelegramAPIError:
            await callback.answer(
                "Сначала откройте ЛС с ботом! Нажмите кнопку «📩 Открыть ЛС бота и принять бой» ниже.",
                show_alert=True,
            )
            return

        p2_name = await _display_name(db, chat_id, callback.from_user)
        ok, msg = await _start_battleship_duel(bot, config, lobby, uid, p2_name)
        await callback.answer(msg[:190], show_alert=not ok)
