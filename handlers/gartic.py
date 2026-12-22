"""Игра «Гартик» (!гартик): голосование за время (15с), рисование в ЛС (Paint Mini App / фото), анонимная оценка 1–5 ⭐ и финал."""

from __future__ import annotations

import asyncio
import logging
import random
import secrets
import time
from collections import Counter
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    User,
    WebAppInfo,
)

from config import Config
from database.db import Database
from services.gartic_web import (
    GarticDrawSession,
    make_blank_canvas_png,
    register_draw_session,
    unregister_game_sessions,
)
from services.permissions import has_permission
from utils.command_filter import PrefixCommand
from utils.constants import (
    GARTIC_DRAW_TIME_OPTIONS,
    GARTIC_LOBBY_SECONDS,
    GARTIC_MAX_PLAYERS,
    GARTIC_MIN_PLAYERS,
    GARTIC_RATE_SECONDS,
    GARTIC_TIME_VOTE_SECONDS,
    GARTIC_TOPICS,
)
from utils.formatting import esc, user_mention

logger = logging.getLogger(__name__)
router = Router(name="gartic")

_STAR_BTNS = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣")


@dataclass
class GarticDrawing:
    author_id: int
    author_name: str
    png_bytes: bytes | None = None
    file_id: str | None = None


@dataclass
class GarticShowcaseItem:
    num: int
    author_id: int
    author_name: str
    png_bytes: bytes | None = None
    file_id: str | None = None
    message_id: int | None = None
    votes: dict[int, int] = field(default_factory=dict)  # voter_id -> 1..5
    vote_done_event: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class GarticGame:
    game_id: str
    chat_id: int
    initiator_id: int
    phase: str = "lobby"  # lobby | time_vote | drawing | voting | finished
    players: dict[int, str] = field(default_factory=dict)  # user_id -> display_name
    lobby_msg_id: int | None = None
    lobby_start_event: asyncio.Event = field(default_factory=asyncio.Event)

    time_votes: dict[int, int] = field(default_factory=dict)  # user_id -> seconds
    time_vote_msg_id: int | None = None
    time_vote_done_event: asyncio.Event = field(default_factory=asyncio.Event)
    draw_seconds: int = 90

    topic: str = ""
    draw_status_msg_id: int | None = None
    drawings: dict[int, GarticDrawing] = field(default_factory=dict)
    all_drawn_event: asyncio.Event = field(default_factory=asyncio.Event)

    showcase: list[GarticShowcaseItem] = field(default_factory=list)
    current_showcase_num: int = 0
    task: asyncio.Task | None = None


# chat_id -> GarticGame
_ACTIVE_GARTIC: dict[int, GarticGame] = {}
# user_id -> chat_id (для приёма фото-рисунка в ЛС во время фазы drawing)
_USER_DRAWING_CHAT: dict[int, int] = {}
# chat_id -> последние темы, чтобы не повторялись подряд
_RECENT_TOPICS: dict[int, list[str]] = {}


def pick_gartic_topic(chat_id: int) -> str:
    """Выбрать случайную тему, не повторяя недавние темы этой беседы."""
    recent = _RECENT_TOPICS.get(chat_id, [])
    pool = [t for t in GARTIC_TOPICS if t not in recent]
    if not pool:
        recent.clear()
        pool = list(GARTIC_TOPICS)
    chosen = random.choice(pool)
    recent.append(chosen)
    if len(recent) > 25:
        recent.pop(0)
    _RECENT_TOPICS[chat_id] = recent
    return chosen


def pick_voted_draw_time(votes: dict[int, int], default_seconds: int = 90) -> int:
    """Выбрать время рисования по итогам голосования (при ничьей — случайный из лидеров)."""
    valid = [sec for sec in votes.values() if sec in GARTIC_DRAW_TIME_OPTIONS]
    if not valid:
        return default_seconds
    counts = Counter(valid)
    max_cnt = max(counts.values())
    leaders = [sec for sec, cnt in counts.items() if cnt == max_cnt]
    return random.choice(leaders)


def rank_gartic_results(items: list[GarticShowcaseItem]) -> list[dict]:
    """Подсчитать средние баллы и отсортировать работы от победителя вниз."""
    ranked: list[dict] = []
    for it in items:
        vcnt = len(it.votes)
        total_stars = sum(it.votes.values())
        avg = (total_stars / vcnt) if vcnt > 0 else 0.0
        ranked.append(
            {
                "item": it,
                "num": it.num,
                "author_id": it.author_id,
                "author_name": it.author_name,
                "votes_count": vcnt,
                "total_stars": total_stars,
                "avg": avg,
            }
        )
    ranked.sort(key=lambda r: (r["avg"], r["total_stars"], r["votes_count"]), reverse=True)
    return ranked


def _cleanup_gartic(game: GarticGame) -> None:
    game.phase = "finished"
    if _ACTIVE_GARTIC.get(game.chat_id) is game:
        _ACTIVE_GARTIC.pop(game.chat_id, None)
    unregister_game_sessions(game.game_id)
    for uid in list(game.players.keys()):
        if _USER_DRAWING_CHAT.get(uid) == game.chat_id:
            _USER_DRAWING_CHAT.pop(uid, None)
    if game.task and not game.task.done() and game.task is not asyncio.current_task():
        game.task.cancel()


def _lobby_text(game: GarticGame) -> str:
    p_lines = [
        f"{idx}. {user_mention(uid, name)}"
        for idx, (uid, name) in enumerate(game.players.items(), start=1)
    ]
    players_block = "\n".join(p_lines) if p_lines else "<i>Пока никто не присоединился...</i>"
    return (
        f"🎨 <b>ГАРТИК — SchoolVips!</b> 🖌\n\n"
        f"<b>Правила игры:</b>\n"
        f"1️⃣ Сначала за <b>{GARTIC_TIME_VOTE_SECONDS} сек.</b> выбираем время рисования (60 / 90 / 120 / 180 сек).\n"
        f"2️⃣ Бот выдает <b>случайную смешную тему</b> и отправляет каждому холст в <b>ЛС</b>.\n"
        f"3️⃣ Потом рисунки анонимно выходят в беседу — участники оценивают их от <b>1 до 5 ⭐</b> (15 сек. на рисунок, за себя голосовать нельзя!).\n"
        f"4️⃣ В финале объявляется победитель и раскрывается, <b>кто какой рисунок нарисовал</b>!\n\n"
        f"🎉 <i>Игра чисто для веселья — без ставок, монет и опыта!</i>\n\n"
        f"👥 <b>Участники ({len(game.players)}/{GARTIC_MAX_PLAYERS}, мин. {GARTIC_MIN_PLAYERS}):</b>\n"
        f"{players_block}\n\n"
        f"⏳ <i>Набор длится {GARTIC_LOBBY_SECONDS} сек. (можно начать досрочно кнопкой ниже).</i>"
    )


def _lobby_keyboard(game: GarticGame, bot_username: str | None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="🎨 Присоединиться", callback_data=f"grt:join:{game.game_id}"),
            InlineKeyboardButton(text="🚪 Выйти", callback_data=f"grt:leave:{game.game_id}"),
        ],
    ]
    if bot_username:
        rows.append([
            InlineKeyboardButton(
                text="📩 Открыть ЛС бота и войти",
                url=f"https://t.me/{bot_username}?start=gartic_{game.chat_id}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="▶️ Начать сейчас", callback_data=f"grt:start:{game.game_id}"),
        InlineKeyboardButton(text="🛑 Отменить", callback_data=f"grt:cancel:{game.game_id}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _time_vote_view(game: GarticGame) -> tuple[str, InlineKeyboardMarkup]:
    counts = Counter(game.time_votes.values())
    lines = [
        "⏱ <b>Гартик — Голосование за время рисования!</b>\n",
        f"Участники игры (<b>{len(game.players)}</b> чел.), выберите длительность раунда:\n",
    ]
    for sec in GARTIC_DRAW_TIME_OPTIONS:
        cnt = counts.get(sec, 0)
        lines.append(f"• <b>{sec} сек.</b> — {cnt} гол.")
    lines.append(
        f"\n🗳 Проголосовало: <b>{len(game.time_votes)} / {len(game.players)}</b>\n"
        f"⏳ <i>На выбор даётся {GARTIC_TIME_VOTE_SECONDS} сек. (переход сразу, когда все проголосуют).</i>"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"⏱ 60 сек ({counts.get(60, 0)})",
                    callback_data=f"grt:tvote:{game.game_id}:60",
                ),
                InlineKeyboardButton(
                    text=f"⏱ 90 сек ({counts.get(90, 0)})",
                    callback_data=f"grt:tvote:{game.game_id}:90",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"⏱ 120 сек ({counts.get(120, 0)})",
                    callback_data=f"grt:tvote:{game.game_id}:120",
                ),
                InlineKeyboardButton(
                    text=f"⏱ 180 сек ({counts.get(180, 0)})",
                    callback_data=f"grt:tvote:{game.game_id}:180",
                ),
            ],
        ]
    )
    return "\n".join(lines), kb


def _draw_status_text(game: GarticGame, note: str = "") -> str:
    done_cnt = len(game.drawings)
    total_cnt = len(game.players)
    status_lines = []
    for uid, name in game.players.items():
        mark = "✅" if uid in game.drawings else "🖌"
        status_lines.append(f"  {mark} {esc(name)}")
    extra = f"\n\n{note}" if note else ""
    return (
        f"🎨 <b>Гартик — Время рисовать!</b>\n\n"
        f"🎯 Тема раунда: <b>«{esc(game.topic)}»</b>\n"
        f"⏱ Время: <b>{game.draw_seconds} сек.</b>\n"
        f"📩 Откройте <b>личные сообщения с ботом</b>, чтобы нарисовать свою работу!\n\n"
        f"📊 <b>Сдали рисунки ({done_cnt} / {total_cnt}):</b>\n"
        + "\n".join(status_lines)
        + extra
    )


def _showcase_caption(
    game: GarticGame, item: GarticShowcaseItem, total_artworks: int, closed: bool = False
) -> str:
    eligible = max(0, len(game.players) - 1)
    if closed:
        return (
            f"🖼 <b>Гартик — Рисунок №{item.num} из {total_artworks}</b>\n"
            f"🎯 Тема: <b>«{esc(game.topic)}»</b>\n\n"
            f"✅ <i>Голосование завершено! Оценок получено: {len(item.votes)}/{eligible}</i>"
        )
    return (
        f"🖼 <b>Гартик — Рисунок №{item.num} из {total_artworks}</b>\n"
        f"🎯 Тема: <b>«{esc(game.topic)}»</b>\n\n"
        f"⭐ <b>Оцените рисунок от 1 до 5!</b>\n"
        f"🗳 Проголосовало: <b>{len(item.votes)} / {eligible}</b> • ⏳ <b>{GARTIC_RATE_SECONDS} сек.</b>\n"
        f"<i>Голосуют только участники игры • Автор за себя голосовать не может!</i>"
    )


def _showcase_keyboard(game: GarticGame, item: GarticShowcaseItem) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(
                text=_STAR_BTNS[score - 1],
                callback_data=f"grt:rate:{game.game_id}:{item.num}:{score}",
            )
            for score in range(1, 6)
        ]]
    )


async def _display_name_for(db: Database, chat_id: int, user: User) -> str:
    m = await db.get_member_with_user(chat_id, user.id)
    nick = (m.get("nickname") or "").strip()
    return nick or user.full_name or f"ID {user.id}"


async def _refresh_lobby_message(bot: Bot, game: GarticGame) -> None:
    if not game.lobby_msg_id or game.phase != "lobby":
        return
    try:
        me = await bot.get_me()
        await bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.lobby_msg_id,
            text=_lobby_text(game),
            reply_markup=_lobby_keyboard(game, me.username),
        )
    except TelegramAPIError:
        pass


async def _refresh_draw_status(bot: Bot, game: GarticGame, note: str = "") -> None:
    if not game.draw_status_msg_id or game.phase != "drawing":
        return
    try:
        await bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.draw_status_msg_id,
            text=_draw_status_text(game, note=note),
        )
    except TelegramAPIError:
        pass


async def _accept_player_drawing(
    bot: Bot,
    game: GarticGame,
    user_id: int,
    *,
    png_bytes: bytes | None = None,
    file_id: str | None = None,
) -> bool:
    """Принять рисунок игрока (из Paint Mini App или фото в ЛС) и разбудить цикл, если сдали все."""
    if game.phase != "drawing" or user_id not in game.players:
        return False
    if user_id in game.drawings:
        return False

    game.drawings[user_id] = GarticDrawing(
        author_id=user_id,
        author_name=game.players[user_id],
        png_bytes=png_bytes,
        file_id=file_id,
    )
    if _USER_DRAWING_CHAT.get(user_id) == game.chat_id:
        _USER_DRAWING_CHAT.pop(user_id, None)

    await _refresh_draw_status(bot, game)
    if len(game.drawings) >= len(game.players):
        game.all_drawn_event.set()
    return True


async def _send_artwork_photo(
    bot: Bot,
    chat_id: int,
    item: GarticShowcaseItem,
    caption: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> Message | None:
    try:
        if item.png_bytes is not None:
            photo = BufferedInputFile(item.png_bytes, filename=f"gartic_{item.num}.png")
            return await bot.send_photo(
                chat_id=chat_id, photo=photo, caption=caption, reply_markup=reply_markup
            )
        if item.file_id:
            return await bot.send_photo(
                chat_id=chat_id, photo=item.file_id, caption=caption, reply_markup=reply_markup
            )
    except TelegramAPIError as exc:
        logger.warning("Не удалось отправить рисунок Гартика в чат %s: %s", chat_id, exc)
    return None


async def join_gartic_from_deeplink(
    bot: Bot, db: Database, chat_id: int, user: User
) -> str:
    """Вход в набор Гартика через deep-link /start gartic_<chat_id>."""
    game = _ACTIVE_GARTIC.get(chat_id)
    if not game or game.phase != "lobby":
        return "ℹ️ Сейчас в этой беседе нет активного набора в игру «Гартик»."
    if user.id in game.players:
        return "✅ Вы уже участвуете в наборе Гартика! Ожидайте старта в беседе."
    if len(game.players) >= GARTIC_MAX_PLAYERS:
        return f"❌ Набор уже заполнен (максимум {GARTIC_MAX_PLAYERS} игроков)."

    await db.upsert_user(user.id, user.username, user.first_name, user.last_name, user.full_name)
    await db.ensure_member(chat_id, user.id)
    game.players[user.id] = await _display_name_for(db, chat_id, user)
    await _refresh_lobby_message(bot, game)
    return (
        f"🎨 <b>Вы успешно присоединились к игре «Гартик»!</b>\n"
        f"Возвращайтесь в беседу — когда игра начнётся, я пришлю сюда тему и холст для рисования!"
    )


# ==============================================================================
# Основной жизненный цикл партии «Гартик»
# ==============================================================================
async def _run_gartic_game(bot: Bot, db: Database, config: Config, game: GarticGame) -> None:
    try:
        # 1. Набор игроков (до 60 сек или досрочный старт)
        try:
            await asyncio.wait_for(game.lobby_start_event.wait(), timeout=GARTIC_LOBBY_SECONDS)
        except asyncio.TimeoutError:
            pass

        if game.phase != "lobby":
            return

        if len(game.players) < GARTIC_MIN_PLAYERS:
            try:
                await bot.send_message(
                    chat_id=game.chat_id,
                    text=(
                        f"🎨 <b>Гартик отменён:</b> набралось слишком мало игроков "
                        f"(нужно минимум {GARTIC_MIN_PLAYERS})."
                    ),
                )
            except TelegramAPIError:
                pass
            return

        # Убираем кнопки набора
        if game.lobby_msg_id:
            try:
                await bot.edit_message_reply_markup(
                    chat_id=game.chat_id, message_id=game.lobby_msg_id, reply_markup=None
                )
            except TelegramAPIError:
                pass

        # 2. Фаза голосования за время рисования (15 сек)
        game.phase = "time_vote"
        tv_text, tv_kb = _time_vote_view(game)
        tv_msg = await bot.send_message(chat_id=game.chat_id, text=tv_text, reply_markup=tv_kb)
        game.time_vote_msg_id = tv_msg.message_id

        try:
            await asyncio.wait_for(game.time_vote_done_event.wait(), timeout=GARTIC_TIME_VOTE_SECONDS)
        except asyncio.TimeoutError:
            pass

        if game.phase != "time_vote":
            return

        game.draw_seconds = pick_voted_draw_time(game.time_votes, default_seconds=90)
        try:
            await bot.edit_message_text(
                chat_id=game.chat_id,
                message_id=tv_msg.message_id,
                text=(
                    f"⏱ <b>Голосование завершено!</b>\n"
                    f"Выбранное время на рисование: <b>{game.draw_seconds} сек.</b>"
                ),
                reply_markup=None,
            )
        except TelegramAPIError:
            pass

        # 3. Фаза рисования в ЛС
        game.phase = "drawing"
        game.topic = pick_gartic_topic(game.chat_id)
        deadline_ts = time.time() + game.draw_seconds
        has_webapp = bool(config.webapp_url and config.webapp_url.startswith("https://"))
        blank_png = None if has_webapp else make_blank_canvas_png(800, 600)

        status_msg = await bot.send_message(
            chat_id=game.chat_id,
            text=_draw_status_text(game),
        )
        game.draw_status_msg_id = status_msg.message_id

        # Рассылаем каждому участнику тему и холст в ЛС
        for uid, uname in list(game.players.items()):
            _USER_DRAWING_CHAT[uid] = game.chat_id
            tok = secrets.token_urlsafe(16)

            async def _on_web_submit(
                submit_uid: int, png_data: bytes, _g: GarticGame = game
            ) -> bool:
                ok = await _accept_player_drawing(bot, _g, submit_uid, png_bytes=png_data)
                if ok:
                    try:
                        await bot.send_message(
                            chat_id=submit_uid,
                            text="✅ <b>Ваш рисунок принят в игру!</b> Возвращайтесь в беседу — скоро начнётся голосование!",
                        )
                    except TelegramAPIError:
                        pass
                return ok

            register_draw_session(
                GarticDrawSession(
                    token=tok,
                    game_id=game.game_id,
                    chat_id=game.chat_id,
                    user_id=uid,
                    user_name=uname,
                    topic=game.topic,
                    deadline_ts=deadline_ts,
                    on_submit=_on_web_submit,
                )
            )

            try:
                if has_webapp:
                    draw_url = f"{config.webapp_url}/gartic/draw?token={tok}"
                    dm_kb = InlineKeyboardMarkup(
                        inline_keyboard=[[
                            InlineKeyboardButton(
                                text="🎨 Открыть холст (Paint)",
                                web_app=WebAppInfo(url=draw_url),
                            )
                        ]]
                    )
                    await bot.send_message(
                        chat_id=uid,
                        text=(
                            f"🎨 <b>ГАРТИК — ПОРА РИСОВАТЬ!</b>\n\n"
                            f"🎯 Ваша тема: <b>«{esc(game.topic)}»</b>\n"
                            f"⏱ Времени на рисунок: <b>{game.draw_seconds} сек.</b>\n\n"
                            f"Нажмите кнопку ниже, чтобы открыть встроенный Paint прямо в Telegram!\n"
                            f"<i>(Также можно просто отправить готовый рисунок картинкой прямо сюда в ЛС.)</i>"
                        ),
                        reply_markup=dm_kb,
                    )
                else:
                    photo = BufferedInputFile(blank_png or make_blank_canvas_png(), filename="canvas.png")
                    await bot.send_photo(
                        chat_id=uid,
                        photo=photo,
                        caption=(
                            f"🎨 <b>ГАРТИК — ПОРА РИСОВАТЬ!</b>\n\n"
                            f"🎯 Ваша тема: <b>«{esc(game.topic)}»</b>\n"
                            f"⏱ Времени на рисунок: <b>{game.draw_seconds} сек.</b>\n\n"
                            f"Нарисуйте рисунок на этом белом листе (или в любом Paint) и отправьте картинку прямо сюда в ЛС боту!"
                        ),
                    )
            except TelegramAPIError as exc:
                logger.debug("Не удалось отправить холст игроку %s в ЛС: %s", uid, exc)

        # Ждём завершения рисования (с напоминанием за 30 сек при раундах >= 90 сек)
        if game.draw_seconds >= 90:
            try:
                await asyncio.wait_for(game.all_drawn_event.wait(), timeout=game.draw_seconds - 30)
            except asyncio.TimeoutError:
                if game.phase == "drawing" and not game.all_drawn_event.is_set():
                    await _refresh_draw_status(bot, game, note="⏰ <b>Осталось 30 секунд!</b> Поторопитесь дорисовать!")
                    try:
                        await asyncio.wait_for(game.all_drawn_event.wait(), timeout=30)
                    except asyncio.TimeoutError:
                        pass
        else:
            try:
                await asyncio.wait_for(game.all_drawn_event.wait(), timeout=game.draw_seconds)
            except asyncio.TimeoutError:
                pass

        # Небольшой буфер 3 сек для автоотправки из Mini App, если сдали ещё не все
        if game.phase == "drawing" and not game.all_drawn_event.is_set():
            try:
                await asyncio.wait_for(game.all_drawn_event.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                pass

        if game.phase != "drawing":
            return

        # Закрываем приём рисунков
        unregister_game_sessions(game.game_id)
        for uid in list(game.players.keys()):
            if _USER_DRAWING_CHAT.get(uid) == game.chat_id:
                _USER_DRAWING_CHAT.pop(uid, None)

        if not game.drawings:
            await bot.send_message(
                chat_id=game.chat_id,
                text="😴 <b>Время вышло!</b> Никто не успел сдать рисунок — партия Гартика завершена.",
            )
            return

        # 4. Фаза анонимного показа и голосования (15 сек на каждый рисунок, досрочный переход!)
        game.phase = "voting"
        submitted_list = list(game.drawings.values())
        random.shuffle(submitted_list)
        game.showcase = [
            GarticShowcaseItem(
                num=i,
                author_id=d.author_id,
                author_name=d.author_name,
                png_bytes=d.png_bytes,
                file_id=d.file_id,
            )
            for i, d in enumerate(submitted_list, start=1)
        ]

        await bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"🖼 <b>Рисование завершено!</b> Сдано работ: <b>{len(game.showcase)}</b>.\n"
                f"🎯 Тема была: <b>«{esc(game.topic)}»</b>\n\n"
                f"Сейчас я по очереди покажу все рисунки <b>анонимно</b> — оценивайте от <b>1 до 5 ⭐</b>!\n"
                f"<i>({GARTIC_RATE_SECONDS} сек. на каждый рисунок, либо сразу следующий, когда все проголосуют.)</i>"
            ),
        )
        await asyncio.sleep(2.0)

        total_artworks = len(game.showcase)
        eligible_voters = max(0, len(game.players) - 1)

        for item in game.showcase:
            if game.phase != "voting":
                return
            game.current_showcase_num = item.num
            sent = await _send_artwork_photo(
                bot,
                game.chat_id,
                item,
                caption=_showcase_caption(game, item, total_artworks, closed=False),
                reply_markup=_showcase_keyboard(game, item) if eligible_voters > 0 else None,
            )
            if sent:
                item.message_id = sent.message_id

            if eligible_voters > 0:
                try:
                    await asyncio.wait_for(item.vote_done_event.wait(), timeout=GARTIC_RATE_SECONDS)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(3.0)

            if game.phase != "voting":
                return

            if item.message_id:
                try:
                    await bot.edit_message_caption(
                        chat_id=game.chat_id,
                        message_id=item.message_id,
                        caption=_showcase_caption(game, item, total_artworks, closed=True),
                        reply_markup=None,
                    )
                except TelegramAPIError:
                    pass
            await asyncio.sleep(1.5)

        # 5. Финал: победитель, его рисунок и раскрытие всех авторов!
        ranked = rank_gartic_results(game.showcase)
        winner = ranked[0]
        winner_item: GarticShowcaseItem = winner["item"]

        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        reveal_lines = ["🎨 <b>Кто что нарисовал (все работы):</b>"]
        for pos, r in enumerate(ranked, start=1):
            badge = medals.get(pos, f"<b>{pos}.</b>")
            reveal_lines.append(
                f"{badge} <b>Рисунок №{r['num']}</b> — {user_mention(r['author_id'], r['author_name'])} "
                f"• ⭐ <b>{r['avg']:.2f}</b> ({r['total_stars']} ⭐ / {r['votes_count']} оц.)"
            )

        # Если кто-то из участников так и не сдал рисунок
        did_not_submit = [
            esc(name) for uid, name in game.players.items() if uid not in game.drawings
        ]
        if did_not_submit:
            reveal_lines.append(f"\n😴 <i>Не успели сдать рисунок: {', '.join(did_not_submit)}</i>")

        reveal_block = "\n".join(reveal_lines)
        winner_header = (
            f"🏆 <b>ПОБЕДИТЕЛЬ ГАРТИКА!</b> 🏆\n\n"
            f"🎯 Тема: <b>«{esc(game.topic)}»</b>\n"
            f"🥇 Победитель: {user_mention(winner['author_id'], winner['author_name'])} "
            f"(<b>Рисунок №{winner['num']}</b>)\n"
            f"⭐ Итоговая оценка: <b>{winner['avg']:.2f} / 5.00</b> "
            f"(сумма: <b>{winner['total_stars']} ⭐</b>)\n\n"
        )
        footer = "\n\n<i>Игра для веселья — без начисления SV и XP! Новая партия: <code>!гартик</code></i>"

        full_caption = winner_header + reveal_block + footer
        if len(full_caption) <= 1000:
            await _send_artwork_photo(bot, game.chat_id, winner_item, caption=full_caption)
        else:
            await _send_artwork_photo(
                bot, game.chat_id, winner_item, caption=(winner_header.strip())
            )
            await bot.send_message(chat_id=game.chat_id, text=reveal_block + footer)

    except asyncio.CancelledError:
        return
    except Exception as exc:
        logger.exception("Ошибка в игре Гартик (чат %s): %s", game.chat_id, exc)
        try:
            await bot.send_message(
                chat_id=game.chat_id,
                text="⚠️ Игра «Гартик» была прервана из-за технической ошибки.",
            )
        except TelegramAPIError:
            pass
    finally:
        _cleanup_gartic(game)


# ==============================================================================
# Команды и callback-обработчики «Гартика»
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("гартик", "гартык", "рисовать", "рисовалка", "gartic"),
)
async def cmd_start_gartic(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """!гартик — запустить игру «Гартик» (рисование на время + анонимная оценка 1–5 ⭐)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if message.chat.id in _ACTIVE_GARTIC:
        await message.reply(
            "🎨 В этой беседе уже идёт партия «Гартика»! Дождитесь её окончания или остановите через <code>!стоп гартик</code>."
        )
        return

    gid = secrets.token_hex(4)
    game = GarticGame(
        game_id=gid,
        chat_id=message.chat.id,
        initiator_id=message.from_user.id,
    )

    # Проверяем, может ли бот писать инициатору в ЛС (если да — сразу добавляем в участники!)
    me = await bot.get_me()
    try:
        await bot.send_chat_action(chat_id=message.from_user.id, action="typing")
        game.players[message.from_user.id] = await _display_name_for(
            db, message.chat.id, message.from_user
        )
    except TelegramAPIError:
        pass

    _ACTIVE_GARTIC[message.chat.id] = game
    sent = await message.reply(
        _lobby_text(game),
        reply_markup=_lobby_keyboard(game, me.username),
    )
    game.lobby_msg_id = sent.message_id
    game.task = asyncio.create_task(
        _run_gartic_game(bot, db, config, game), name=f"gartic_{message.chat.id}"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп гартик", "отмена гартик", "стоп гартык"),
)
async def cmd_stop_gartic(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """!стоп гартик — досрочно остановить текущую партию Гартика."""
    if not message.from_user:
        return
    game = _ACTIVE_GARTIC.get(message.chat.id)
    if not game:
        await message.reply("ℹ️ В этой беседе сейчас нет активной игры «Гартик».")
        return

    uid = message.from_user.id
    allowed = uid == game.initiator_id or await has_permission(
        bot, db, config, message.chat.id, uid, "can_delete"
    )
    if not allowed:
        await message.reply("❌ Остановить «Гартик» может только инициатор партии или администрация.")
        return

    _cleanup_gartic(game)
    await message.reply("🛑 Игра <b>«Гартик»</b> остановлена.")


@router.callback_query(F.data.startswith("grt:"))
async def cb_gartic_actions(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return

    action = parts[1]
    gid = parts[2]
    chat_id = callback.message.chat.id
    game = _ACTIVE_GARTIC.get(chat_id)
    if not game or game.game_id != gid:
        await callback.answer("Эта партия Гартика уже завершена.", show_alert=True)
        return

    uid = callback.from_user.id

    # --- Набор игроков ---
    if action == "join":
        if game.phase != "lobby":
            await callback.answer("Набор уже закрыт — игра уже началась!", show_alert=True)
            return
        if uid in game.players:
            await callback.answer("Вы уже в списке участников ✅")
            return
        if len(game.players) >= GARTIC_MAX_PLAYERS:
            await callback.answer(f"Достигнут лимит участников ({GARTIC_MAX_PLAYERS}).", show_alert=True)
            return

        # Убеждаемся, что бот сможет прислать игроку холст в ЛС!
        try:
            await bot.send_chat_action(chat_id=uid, action="typing")
        except TelegramAPIError:
            await callback.answer(
                "Сначала откройте ЛС с ботом! Нажмите кнопку «📩 Открыть ЛС бота и войти» ниже и нажмите /start.",
                show_alert=True,
            )
            return

        game.players[uid] = await _display_name_for(db, chat_id, callback.from_user)
        await _refresh_lobby_message(bot, game)
        await callback.answer("🎨 Вы в игре! Ждите старта.")
        return

    if action == "leave":
        if game.phase != "lobby":
            await callback.answer("Нельзя выйти — игра уже идёт!", show_alert=True)
            return
        if uid not in game.players:
            await callback.answer("Вы и не участвовали в наборе.")
            return
        game.players.pop(uid, None)
        await _refresh_lobby_message(bot, game)
        await callback.answer("Вы покинули набор.")
        return

    if action == "start":
        if game.phase != "lobby":
            await callback.answer("Игра уже запущена!")
            return
        allowed = uid == game.initiator_id or await has_permission(
            bot, db, config, chat_id, uid, "can_delete"
        )
        if not allowed:
            await callback.answer("Запустить досрочно может только создатель лобби или админ.", show_alert=True)
            return
        if len(game.players) < GARTIC_MIN_PLAYERS:
            await callback.answer(
                f"Нужно минимум {GARTIC_MIN_PLAYERS} игрока (сейчас: {len(game.players)}).",
                show_alert=True,
            )
            return
        game.lobby_start_event.set()
        await callback.answer("▶️ Запускаем голосование за время!")
        return

    if action == "cancel":
        allowed = uid == game.initiator_id or await has_permission(
            bot, db, config, chat_id, uid, "can_delete"
        )
        if not allowed:
            await callback.answer("Отменить игру может только инициатор или администрация.", show_alert=True)
            return
        _cleanup_gartic(game)
        try:
            await callback.message.edit_text("🛑 Набор в игру <b>«Гартик»</b> отменён.")
        except TelegramBadRequest:
            pass
        await callback.answer("Игра отменена.")
        return

    # --- Голосование за время рисования (15 сек) ---
    if action == "tvote" and len(parts) == 4 and parts[3].isdigit():
        if game.phase != "time_vote":
            await callback.answer("Голосование за время уже завершено!", show_alert=True)
            return
        if uid not in game.players:
            await callback.answer("❌ Выбирать время могут только участники этой партии!", show_alert=True)
            return
        sec = int(parts[3])
        if sec not in GARTIC_DRAW_TIME_OPTIONS:
            return
        game.time_votes[uid] = sec
        tv_text, tv_kb = _time_vote_view(game)
        try:
            await callback.message.edit_text(tv_text, reply_markup=tv_kb)
        except TelegramBadRequest:
            pass
        await callback.answer(f"Ваш голос: {sec} сек. ✅")
        if len(game.time_votes) >= len(game.players):
            game.time_vote_done_event.set()
        return

    # --- Анонимная оценка рисунка (1–5 ⭐) ---
    if action == "rate" and len(parts) == 5 and parts[3].isdigit() and parts[4].isdigit():
        if game.phase != "voting":
            await callback.answer("Голосование уже завершено!", show_alert=True)
            return
        art_num = int(parts[3])
        score = int(parts[4])
        if not (1 <= score <= 5):
            return
        if art_num != game.current_showcase_num:
            await callback.answer("Оценка этого рисунка уже закрыта!", show_alert=True)
            return
        if uid not in game.players:
            await callback.answer("❌ Голосовать могут только участники этой игры!", show_alert=True)
            return

        item = next((x for x in game.showcase if x.num == art_num), None)
        if not item:
            return
        if uid == item.author_id:
            await callback.answer("🙈 Это ваш собственный рисунок — голосовать за себя нельзя!", show_alert=True)
            return

        item.votes[uid] = score
        eligible = max(0, len(game.players) - 1)
        try:
            await callback.message.edit_caption(
                caption=_showcase_caption(game, item, len(game.showcase), closed=False),
                reply_markup=_showcase_keyboard(game, item),
            )
        except TelegramBadRequest:
            pass
        await callback.answer(f"Вы поставили {score} ⭐ рисунку №{art_num}!")

        if len(item.votes) >= eligible:
            item.vote_done_event.set()
        return


# ==============================================================================
# Запасной приём рисунка обычным фото/картинкой в ЛС во время раунда
# ==============================================================================
@router.message(
    F.chat.type == ChatType.PRIVATE,
    F.photo | F.document,
    F.from_user.func(lambda u: u is not None and u.id in _USER_DRAWING_CHAT),
)
async def dm_gartic_photo_fallback(message: Message, bot: Bot) -> None:
    """Если игрок отправил картинку прямо в ЛС во время фазы рисования — принимаем её в игру!"""
    if not message.from_user:
        return
    uid = message.from_user.id
    chat_id = _USER_DRAWING_CHAT.get(uid)
    if chat_id is None:
        return
    game = _ACTIVE_GARTIC.get(chat_id)
    if not game or game.phase != "drawing" or uid not in game.players:
        _USER_DRAWING_CHAT.pop(uid, None)
        return

    file_id: str | None = None
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        file_id = message.document.file_id
    else:
        return

    ok = await _accept_player_drawing(bot, game, uid, file_id=file_id)
    if ok:
        await message.reply(
            "✅ <b>Ваш рисунок принят в игру!</b>\n"
            "Возвращайтесь в беседу — как только все сдадут работы (или выйдет время), начнётся анонимное голосование!"
        )
    else:
        await message.reply("ℹ️ Вы уже отправили рисунок в этот раунд (или приём уже закрыт).")
