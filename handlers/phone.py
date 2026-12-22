"""Игра «Сломанный телефон» (Gartic Phone — !телефон): фраза -> рисунок в Paint -> догадка -> показ альбомов!"""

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
from utils.constants import GARTIC_TOPICS
from utils.formatting import esc, user_mention

logger = logging.getLogger(__name__)
router = Router(name="phone")

PHONE_MIN_PLAYERS = 2
PHONE_MAX_PLAYERS = 10
PHONE_LOBBY_SECONDS = 60
PHONE_TEXT_SECONDS = 45
PHONE_DRAW_SECONDS = 90
PHONE_VOTE_SECONDS = 15


@dataclass
class PhoneEntry:
    kind: str  # "write" | "draw" | "guess"
    author_id: int
    author_name: str
    text: str = ""
    png_bytes: bytes | None = None
    file_id: str | None = None


@dataclass
class PhoneChain:
    chain_idx: int
    owner_id: int
    owner_name: str
    entries: list[PhoneEntry] = field(default_factory=list)


@dataclass
class PhoneGame:
    game_id: str
    chat_id: int
    initiator_id: int
    phase: str = "lobby"  # lobby | playing | voting | finished
    players: dict[int, str] = field(default_factory=dict)
    player_order: list[int] = field(default_factory=list)
    lobby_msg_id: int | None = None
    lobby_start_event: asyncio.Event = field(default_factory=asyncio.Event)

    chains: list[PhoneChain] = field(default_factory=list)
    current_step: int = 0
    total_steps: int = 0
    current_kind: str = ""  # "write" | "draw" | "guess"
    step_submitted: set[int] = field(default_factory=set)
    step_assignments: dict[int, int] = field(default_factory=dict)  # user_id -> chain_idx
    step_done_event: asyncio.Event = field(default_factory=asyncio.Event)
    status_msg_id: int | None = None

    album_votes: dict[int, int] = field(default_factory=dict)  # voter_id -> chain_idx
    vote_msg_id: int | None = None
    vote_done_event: asyncio.Event = field(default_factory=asyncio.Event)

    task: asyncio.Task | None = None


_ACTIVE_PHONE: dict[int, PhoneGame] = {}
# user_id -> (chat_id, expected_mode: "text" | "draw")
_USER_PHONE_EXPECT: dict[int, tuple[int, str]] = {}


def calc_phone_step_kinds(n_players: int) -> list[str]:
    """Определить последовательность шагов (фраза -> рисунок -> догадка -> ...), не превышая 5 раундов."""
    if n_players <= 2:
        return ["write", "draw", "guess"]
    pattern = ["write", "draw", "guess", "draw", "guess"]
    return pattern[: min(n_players, len(pattern))]


def assign_chain_for_step(player_idx: int, step_idx: int, n_players: int) -> int:
    """Назначить игроку чужую цепочку на каждом шаге (циклический сдвиг)."""
    return (player_idx - step_idx) % n_players


def _cleanup_phone(game: PhoneGame) -> None:
    game.phase = "finished"
    if _ACTIVE_PHONE.get(game.chat_id) is game:
        _ACTIVE_PHONE.pop(game.chat_id, None)
    unregister_game_sessions(game.game_id)
    for uid in list(game.players.keys()):
        exp = _USER_PHONE_EXPECT.get(uid)
        if exp and exp[0] == game.chat_id:
            _USER_PHONE_EXPECT.pop(uid, None)
    if game.task and not game.task.done() and game.task is not asyncio.current_task():
        game.task.cancel()


async def _display_name_for(db: Database, chat_id: int, user: User) -> str:
    m = await db.get_member_with_user(chat_id, user.id)
    nick = (m.get("nickname") or "").strip()
    return nick or user.full_name or f"ID {user.id}"


def _lobby_text(game: PhoneGame) -> str:
    p_lines = [
        f"{i}. {user_mention(uid, name)}"
        for i, (uid, name) in enumerate(game.players.items(), start=1)
    ]
    p_block = "\n".join(p_lines) if p_lines else "<i>Пока никто не присоединился...</i>"
    return (
        f"📞 <b>СЛОМАННЫЙ ТЕЛЕФОН (Gartic Phone) — SchoolVips!</b> 🎨\n\n"
        f"<b>Как играем:</b>\n"
        f"1️⃣ Каждый в ЛС придумывает любую безумную фразу.\n"
        f"2️⃣ Следующий игрок получает чужую фразу и <b>рисует её в Paint</b>.\n"
        f"3️⃣ Следующий видит только рисунок и <b>угадывает, что там нарисовано</b>!\n"
        f"4️⃣ В финале бот показывает все альбомы целиком — и выбираем самый смешной! 😂\n\n"
        f"🎉 <i>Чистое веселье — без монет и опыта!</i>\n\n"
        f"👥 <b>Участники ({len(game.players)}/{PHONE_MAX_PLAYERS}, мин. {PHONE_MIN_PLAYERS}):</b>\n"
        f"{p_block}\n\n"
        f"⏳ <i>Набор: {PHONE_LOBBY_SECONDS} сек. (можно начать сразу кнопкой ниже).</i>"
    )


def _lobby_keyboard(game: PhoneGame, bot_username: str | None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="📞 Присоединиться", callback_data=f"phn:join:{game.game_id}"),
            InlineKeyboardButton(text="🚪 Выйти", callback_data=f"phn:leave:{game.game_id}"),
        ]
    ]
    if bot_username:
        rows.append([
            InlineKeyboardButton(
                text="📩 Открыть ЛС бота и войти",
                url=f"https://t.me/{bot_username}?start=phone_{game.chat_id}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="▶️ Начать сейчас", callback_data=f"phn:start:{game.game_id}"),
        InlineKeyboardButton(text="🛑 Отменить", callback_data=f"phn:cancel:{game.game_id}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _refresh_lobby(bot: Bot, game: PhoneGame) -> None:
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


def _step_status_text(game: PhoneGame, duration_sec: int) -> str:
    kind_titles = {
        "write": "✍️ Придумываем смешные фразы в ЛС!",
        "draw": "🎨 Рисуем чужую фразу в Paint (в ЛС)!",
        "guess": "🤔 Угадываем, что нарисовано (в ЛС)!",
    }
    title = kind_titles.get(game.current_kind, "Идёт раунд")
    rows = []
    for uid in game.player_order:
        mark = "✅" if uid in game.step_submitted else "⏳"
        rows.append(f"  {mark} {esc(game.players.get(uid, str(uid)))}")
    return (
        f"📞 <b>Сломанный телефон — Раунд {game.current_step + 1} из {game.total_steps}</b>\n\n"
        f"<b>{title}</b>\n"
        f"⏱ Время на шаг: <b>{duration_sec} сек.</b>\n\n"
        f"📊 <b>Готово ({len(game.step_submitted)}/{len(game.player_order)}):</b>\n"
        + "\n".join(rows)
    )


async def _refresh_step_status(bot: Bot, game: PhoneGame, duration_sec: int) -> None:
    if not game.status_msg_id or game.phase != "playing":
        return
    try:
        await bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.status_msg_id,
            text=_step_status_text(game, duration_sec),
        )
    except TelegramAPIError:
        pass


def _album_vote_view(game: PhoneGame) -> tuple[str, InlineKeyboardMarkup]:
    counts = Counter(game.album_votes.values())
    lines = [
        "🏆 <b>Голосование — какой альбом самый смешной?</b>\n",
        f"🗳 Проголосовало: <b>{len(game.album_votes)} / {len(game.player_order)}</b> • ⏳ <b>{PHONE_VOTE_SECONDS} сек.</b>\n",
    ]
    kb_rows: list[list[InlineKeyboardButton]] = []
    pair: list[InlineKeyboardButton] = []
    for ch in game.chains:
        cnt = counts.get(ch.chain_idx, 0)
        lines.append(f"• 📖 Альбом №{ch.chain_idx + 1} ({esc(ch.owner_name)}) — <b>{cnt}</b> гол.")
        pair.append(
            InlineKeyboardButton(
                text=f"📖 №{ch.chain_idx + 1} ({cnt})",
                callback_data=f"phn:avote:{game.game_id}:{ch.chain_idx}",
            )
        )
        if len(pair) == 2:
            kb_rows.append(pair)
            pair = []
    if pair:
        kb_rows.append(pair)
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


async def _record_step_submission(
    bot: Bot,
    game: PhoneGame,
    user_id: int,
    duration_sec: int,
    *,
    text: str = "",
    png_bytes: bytes | None = None,
    file_id: str | None = None,
) -> bool:
    if game.phase != "playing" or user_id in game.step_submitted:
        return False
    chain_idx = game.step_assignments.get(user_id)
    if chain_idx is None:
        return False

    chain = game.chains[chain_idx]
    chain.entries.append(
        PhoneEntry(
            kind=game.current_kind,
            author_id=user_id,
            author_name=game.players.get(user_id, f"ID {user_id}"),
            text=text,
            png_bytes=png_bytes,
            file_id=file_id,
        )
    )
    game.step_submitted.add(user_id)
    exp = _USER_PHONE_EXPECT.get(user_id)
    if exp and exp[0] == game.chat_id:
        _USER_PHONE_EXPECT.pop(user_id, None)

    await _refresh_step_status(bot, game, duration_sec)
    if len(game.step_submitted) >= len(game.player_order):
        game.step_done_event.set()
    return True


async def join_phone_from_deeplink(
    bot: Bot, db: Database, chat_id: int, user: User
) -> str:
    """Вход в «Сломанный телефон» через /start phone_<chat_id>."""
    game = _ACTIVE_PHONE.get(chat_id)
    if not game or game.phase != "lobby":
        return "ℹ️ Сейчас в этой беседе нет активного набора в «Сломанный телефон»."
    if user.id in game.players:
        return "✅ Вы уже в списке участников! Ожидайте старта в беседе."
    if len(game.players) >= PHONE_MAX_PLAYERS:
        return f"❌ Набор уже заполнен (максимум {PHONE_MAX_PLAYERS} игроков)."

    await db.upsert_user(user.id, user.username, user.first_name, user.last_name, user.full_name)
    await db.ensure_member(chat_id, user.id)
    game.players[user.id] = await _display_name_for(db, chat_id, user)
    await _refresh_lobby(bot, game)
    return (
        "📞 <b>Вы в игре «Сломанный телефон»!</b>\n"
        "Возвращайтесь в беседу — когда партия начнётся, задания будут приходить прямо сюда в ЛС!"
    )


async def _run_phone_game(bot: Bot, db: Database, config: Config, game: PhoneGame) -> None:
    try:
        # 1. Набор игроков
        try:
            await asyncio.wait_for(game.lobby_start_event.wait(), timeout=PHONE_LOBBY_SECONDS)
        except asyncio.TimeoutError:
            pass

        if game.phase != "lobby":
            return

        if len(game.players) < PHONE_MIN_PLAYERS:
            try:
                await bot.send_message(
                    chat_id=game.chat_id,
                    text=f"📞 <b>Сломанный телефон отменён:</b> нужно минимум {PHONE_MIN_PLAYERS} игрока.",
                )
            except TelegramAPIError:
                pass
            return

        if game.lobby_msg_id:
            try:
                await bot.edit_message_reply_markup(
                    chat_id=game.chat_id, message_id=game.lobby_msg_id, reply_markup=None
                )
            except TelegramAPIError:
                pass

        # Инициализируем порядок и цепочки
        game.phase = "playing"
        game.player_order = list(game.players.keys())
        random.shuffle(game.player_order)
        n = len(game.player_order)
        step_kinds = calc_phone_step_kinds(n)
        game.total_steps = len(step_kinds)
        game.chains = [
            PhoneChain(chain_idx=i, owner_id=uid, owner_name=game.players[uid])
            for i, uid in enumerate(game.player_order)
        ]

        has_webapp = bool(config.webapp_url and config.webapp_url.startswith("https://"))

        # 2. Проходим шаги цепочки
        for s_idx, kind in enumerate(step_kinds):
            if game.phase != "playing":
                return

            game.current_step = s_idx
            game.current_kind = kind
            game.step_submitted.clear()
            game.step_done_event = asyncio.Event()
            game.step_assignments = {
                uid: assign_chain_for_step(p_idx, s_idx, n)
                for p_idx, uid in enumerate(game.player_order)
            }
            unregister_game_sessions(game.game_id)

            duration = PHONE_DRAW_SECONDS if kind == "draw" else PHONE_TEXT_SECONDS
            st_msg = await bot.send_message(
                chat_id=game.chat_id,
                text=_step_status_text(game, duration),
            )
            game.status_msg_id = st_msg.message_id

            deadline_ts = time.time() + duration
            blank_png = make_blank_canvas_png(800, 600) if (kind == "draw" and not has_webapp) else None

            # Рассылаем персональные задания каждому игроку в ЛС
            for uid in game.player_order:
                c_idx = game.step_assignments[uid]
                chain = game.chains[c_idx]
                prev_entry = chain.entries[-1] if chain.entries else None

                try:
                    if kind == "write":
                        _USER_PHONE_EXPECT[uid] = (game.chat_id, "text")
                        await bot.send_message(
                            chat_id=uid,
                            text=(
                                f"📞 <b>Сломанный телефон — Раунд 1/{game.total_steps}</b>\n\n"
                                f"✍️ <b>Придумайте любую смешную фразу</b>, которую другой игрок будет рисовать!\n"
                                f"<i>Пример: «Кот-хакер взламывает школьный буфет»</i>\n\n"
                                f"⏱ У вас <b>{duration} сек.</b> — просто напишите фразу сюда в чат!"
                            ),
                        )
                    elif kind == "draw":
                        _USER_PHONE_EXPECT[uid] = (game.chat_id, "draw")
                        prompt_text = (prev_entry.text if prev_entry else "") or random.choice(GARTIC_TOPICS)
                        tok = secrets.token_urlsafe(16)

                        async def _on_draw_submit(
                            sub_uid: int,
                            png_data: bytes,
                            _g: PhoneGame = game,
                            _dur: int = duration,
                        ) -> bool:
                            ok = await _record_step_submission(
                                bot, _g, sub_uid, _dur, png_bytes=png_data
                            )
                            if ok:
                                try:
                                    await bot.send_message(
                                        chat_id=sub_uid,
                                        text="✅ <b>Рисунок принят!</b> Ждём остальных игроков...",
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
                                user_name=game.players[uid],
                                topic=prompt_text,
                                deadline_ts=deadline_ts,
                                on_submit=_on_draw_submit,
                            )
                        )
                        if has_webapp:
                            draw_url = f"{config.webapp_url}/gartic/draw?token={tok}"
                            kb = InlineKeyboardMarkup(
                                inline_keyboard=[[
                                    InlineKeyboardButton(
                                        text="🎨 Нарисовать в Paint",
                                        web_app=WebAppInfo(url=draw_url),
                                    )
                                ]]
                            )
                            await bot.send_message(
                                chat_id=uid,
                                text=(
                                    f"📞 <b>Сломанный телефон — Раунд {s_idx + 1}/{game.total_steps}</b>\n\n"
                                    f"🎨 <b>Нарисуйте эту фразу:</b>\n"
                                    f"<blockquote>«{esc(prompt_text)}»</blockquote>\n\n"
                                    f"⏱ Времени: <b>{duration} сек.</b> Нажмите кнопку ниже (или отправьте фото рисунка сюда)."
                                ),
                                reply_markup=kb,
                            )
                        else:
                            photo = BufferedInputFile(blank_png or make_blank_canvas_png(), filename="canvas.png")
                            await bot.send_photo(
                                chat_id=uid,
                                photo=photo,
                                caption=(
                                    f"📞 <b>Раунд {s_idx + 1}/{game.total_steps} — Нарисуйте фразу:</b>\n"
                                    f"«{esc(prompt_text)}»\n\n"
                                    f"⏱ У вас {duration} сек. Отправьте рисунок сюда в ЛС!"
                                ),
                            )
                    else:  # guess
                        _USER_PHONE_EXPECT[uid] = (game.chat_id, "text")
                        cap = (
                            f"📞 <b>Сломанный телефон — Раунд {s_idx + 1}/{game.total_steps}</b>\n\n"
                            f"🤔 <b>Что здесь нарисовано?</b>\n"
                            f"Напишите вашу догадку одной фразой прямо сюда в ЛС!\n"
                            f"⏱ Времени: <b>{duration} сек.</b>"
                        )
                        if prev_entry and prev_entry.png_bytes is not None:
                            photo = BufferedInputFile(prev_entry.png_bytes, filename="guess.png")
                            await bot.send_photo(chat_id=uid, photo=photo, caption=cap)
                        elif prev_entry and prev_entry.file_id:
                            await bot.send_photo(chat_id=uid, photo=prev_entry.file_id, caption=cap)
                        else:
                            await bot.send_message(chat_id=uid, text=cap)
                except TelegramAPIError as exc:
                    logger.debug("Phone DM ошибка для %s: %s", uid, exc)

            # Ждём завершения шага (ранний выход когда все сдали)
            try:
                await asyncio.wait_for(game.step_done_event.wait(), timeout=duration)
            except asyncio.TimeoutError:
                if kind == "draw" and not game.step_done_event.is_set():
                    # 3 сек буфер для автоотправки из Mini App
                    try:
                        await asyncio.wait_for(game.step_done_event.wait(), timeout=3.0)
                    except asyncio.TimeoutError:
                        pass

            if game.phase != "playing":
                return

            # Заполняем заглушками тех, кто не успел сдать шаг, чтобы ни один альбом не сломался
            unregister_game_sessions(game.game_id)
            for uid in game.player_order:
                exp = _USER_PHONE_EXPECT.get(uid)
                if exp and exp[0] == game.chat_id:
                    _USER_PHONE_EXPECT.pop(uid, None)
                if uid not in game.step_submitted:
                    c_idx = game.step_assignments[uid]
                    chain = game.chains[c_idx]
                    if kind == "write":
                        chain.entries.append(
                            PhoneEntry(
                                kind="write",
                                author_id=uid,
                                author_name=game.players[uid],
                                text=random.choice(GARTIC_TOPICS),
                            )
                        )
                    elif kind == "draw":
                        chain.entries.append(
                            PhoneEntry(
                                kind="draw",
                                author_id=uid,
                                author_name=game.players[uid],
                                png_bytes=make_blank_canvas_png(800, 600),
                            )
                        )
                    else:
                        chain.entries.append(
                            PhoneEntry(
                                kind="guess",
                                author_id=uid,
                                author_name=game.players[uid],
                                text="(не успел разгадать 😅)",
                            )
                        )

        # 3. Кинопоказ всех альбомов в беседе!
        await bot.send_message(
            chat_id=game.chat_id,
            text=(
                "🎬 <b>ВСЕ РАУНДЫ ЗАВЕРШЕНЫ — ПОКАЗ АЛЬБОМОВ!</b> 😂\n\n"
                "Смотрите, во что превратились ваши фразы!"
            ),
        )
        await asyncio.sleep(2.0)

        for ch in game.chains:
            if game.phase != "playing":
                return
            await bot.send_message(
                chat_id=game.chat_id,
                text=f"📖 <b>━━━ Альбом №{ch.chain_idx + 1} (начал {esc(ch.owner_name)}) ━━━</b>",
            )
            await asyncio.sleep(1.0)
            for step_num, entry in enumerate(ch.entries, start=1):
                if game.phase != "playing":
                    return
                author_str = user_mention(entry.author_id, entry.author_name)
                if entry.kind == "write":
                    await bot.send_message(
                        chat_id=game.chat_id,
                        text=f"<b>{step_num}.</b> ✍️ {author_str} загадал(а):\n<blockquote>«{esc(entry.text)}»</blockquote>",
                    )
                elif entry.kind == "guess":
                    await bot.send_message(
                        chat_id=game.chat_id,
                        text=f"<b>{step_num}.</b> 🤔 {author_str} увидел(а) здесь:\n<blockquote>«{esc(entry.text)}»</blockquote>",
                    )
                else:
                    cap = f"<b>{step_num}.</b> 🎨 {author_str} нарисовал(а):"
                    try:
                        if entry.png_bytes is not None:
                            photo = BufferedInputFile(entry.png_bytes, filename=f"album_{ch.chain_idx}_{step_num}.png")
                            await bot.send_photo(chat_id=game.chat_id, photo=photo, caption=cap)
                        elif entry.file_id:
                            await bot.send_photo(chat_id=game.chat_id, photo=entry.file_id, caption=cap)
                    except TelegramAPIError:
                        pass
                await asyncio.sleep(2.0)
            await asyncio.sleep(1.2)

        # 4. Голосование за самый смешной альбом (15 сек)
        game.phase = "voting"
        v_text, v_kb = _album_vote_view(game)
        v_msg = await bot.send_message(chat_id=game.chat_id, text=v_text, reply_markup=v_kb)
        game.vote_msg_id = v_msg.message_id

        try:
            await asyncio.wait_for(game.vote_done_event.wait(), timeout=PHONE_VOTE_SECONDS)
        except asyncio.TimeoutError:
            pass

        if game.phase != "voting":
            return

        try:
            await bot.edit_message_reply_markup(
                chat_id=game.chat_id, message_id=v_msg.message_id, reply_markup=None
            )
        except TelegramAPIError:
            pass

        if game.album_votes:
            counts = Counter(game.album_votes.values())
            max_v = max(counts.values())
            win_idxs = [idx for idx, c in counts.items() if c == max_v]
            winners_str = ", ".join(
                f"<b>Альбом №{idx + 1}</b> ({esc(game.chains[idx].owner_name)})" for idx in win_idxs
            )
            await bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"🏆 <b>САМЫЙ СМЕШНОЙ АЛЬБОМ ПАРТИИ!</b> 🏆\n\n"
                    f"🥇 Победитель: {winners_str} — <b>{max_v} гол.</b>!\n\n"
                    f"<i>Игра для души — без SV и XP! Сыграть ещё раз: <code>!телефон</code></i>"
                ),
            )
        else:
            await bot.send_message(
                chat_id=game.chat_id,
                text=(
                    "🎉 <b>Партия «Сломанный телефон» завершена!</b>\n"
                    "Победила дружба и кривые рисунки 😂\n\n"
                    "<i>Сыграть ещё раз: <code>!телефон</code></i>"
                ),
            )

    except asyncio.CancelledError:
        return
    except Exception as exc:
        logger.exception("Ошибка в «Сломанном телефоне» (чат %s): %s", game.chat_id, exc)
        try:
            await bot.send_message(
                chat_id=game.chat_id,
                text="⚠️ Игра «Сломанный телефон» прервана из-за технической ошибки.",
            )
        except TelegramAPIError:
            pass
    finally:
        _cleanup_phone(game)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("телефон", "сломанный телефон", "гартик фон", "phone"),
)
async def cmd_start_phone(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """!телефон — запустить игру «Сломанный телефон» (Gartic Phone)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return
    if message.chat.id in _ACTIVE_PHONE:
        await message.reply(
            "📞 В этой беседе уже идёт «Сломанный телефон»! Остановить: <code>!стоп телефон</code>."
        )
        return

    gid = secrets.token_hex(4)
    game = PhoneGame(game_id=gid, chat_id=message.chat.id, initiator_id=message.from_user.id)
    me = await bot.get_me()
    try:
        await bot.send_chat_action(chat_id=message.from_user.id, action="typing")
        game.players[message.from_user.id] = await _display_name_for(
            db, message.chat.id, message.from_user
        )
    except TelegramAPIError:
        pass

    _ACTIVE_PHONE[message.chat.id] = game
    sent = await message.reply(_lobby_text(game), reply_markup=_lobby_keyboard(game, me.username))
    game.lobby_msg_id = sent.message_id
    game.task = asyncio.create_task(
        _run_phone_game(bot, db, config, game), name=f"phone_{message.chat.id}"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп телефон", "отмена телефон"),
)
async def cmd_stop_phone(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    if not message.from_user:
        return
    game = _ACTIVE_PHONE.get(message.chat.id)
    if not game:
        await message.reply("ℹ️ Сейчас в беседе нет активной игры «Сломанный телефон».")
        return
    uid = message.from_user.id
    allowed = uid == game.initiator_id or await has_permission(
        bot, db, config, message.chat.id, uid, "can_delete"
    )
    if not allowed:
        await message.reply("❌ Остановить игру может только её инициатор или администрация.")
        return
    _cleanup_phone(game)
    await message.reply("🛑 Игра <b>«Сломанный телефон»</b> остановлена.")


@router.callback_query(F.data.startswith("phn:"))
async def cb_phone_actions(
    callback: CallbackQuery, bot: Bot, db: Database, config: Config
) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return
    action, gid = parts[1], parts[2]
    chat_id = callback.message.chat.id
    game = _ACTIVE_PHONE.get(chat_id)
    if not game or game.game_id != gid:
        await callback.answer("Эта партия уже завершена.", show_alert=True)
        return
    uid = callback.from_user.id

    if action == "join":
        if game.phase != "lobby":
            await callback.answer("Набор уже закрыт!", show_alert=True)
            return
        if uid in game.players:
            await callback.answer("Вы уже в списке участников ✅")
            return
        if len(game.players) >= PHONE_MAX_PLAYERS:
            await callback.answer(f"Максимум {PHONE_MAX_PLAYERS} игроков.", show_alert=True)
            return
        try:
            await bot.send_chat_action(chat_id=uid, action="typing")
        except TelegramAPIError:
            await callback.answer(
                "Сначала откройте ЛС с ботом! Нажмите кнопку «📩 Открыть ЛС бота и войти» ниже.",
                show_alert=True,
            )
            return
        game.players[uid] = await _display_name_for(db, chat_id, callback.from_user)
        await _refresh_lobby(bot, game)
        await callback.answer("📞 Вы в игре!")
        return

    if action == "leave":
        if game.phase != "lobby":
            await callback.answer("Игра уже идёт!", show_alert=True)
            return
        game.players.pop(uid, None)
        await _refresh_lobby(bot, game)
        await callback.answer("Вы вышли из набора.")
        return

    if action == "start":
        if game.phase != "lobby":
            await callback.answer("Игра уже запущена!")
            return
        allowed = uid == game.initiator_id or await has_permission(
            bot, db, config, chat_id, uid, "can_delete"
        )
        if not allowed:
            await callback.answer("Начать досрочно может инициатор или админ.", show_alert=True)
            return
        if len(game.players) < PHONE_MIN_PLAYERS:
            await callback.answer(f"Нужно минимум {PHONE_MIN_PLAYERS} игрока.", show_alert=True)
            return
        game.lobby_start_event.set()
        await callback.answer("▶️ Запускаем «Сломанный телефон»!")
        return

    if action == "cancel":
        allowed = uid == game.initiator_id or await has_permission(
            bot, db, config, chat_id, uid, "can_delete"
        )
        if not allowed:
            await callback.answer("Отменить может инициатор или админ.", show_alert=True)
            return
        _cleanup_phone(game)
        try:
            await callback.message.edit_text("🛑 Набор в «Сломанный телефон» отменён.")
        except TelegramBadRequest:
            pass
        await callback.answer("Отменено.")
        return

    if action == "avote" and len(parts) == 4 and parts[3].isdigit():
        if game.phase != "voting":
            await callback.answer("Голосование уже закрыто!", show_alert=True)
            return
        if uid not in game.players:
            await callback.answer("❌ Голосовать могут только участники этой партии!", show_alert=True)
            return
        c_idx = int(parts[3])
        if not (0 <= c_idx < len(game.chains)):
            return
        game.album_votes[uid] = c_idx
        v_text, v_kb = _album_vote_view(game)
        try:
            await callback.message.edit_text(v_text, reply_markup=v_kb)
        except TelegramBadRequest:
            pass
        await callback.answer(f"Ваш голос: Альбом №{c_idx + 1} ✅")
        if len(game.album_votes) >= len(game.player_order):
            game.vote_done_event.set()


@router.message(
    F.chat.type == ChatType.PRIVATE,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.startswith("!"),
    F.from_user.func(
        lambda u: u is not None and u.id in _USER_PHONE_EXPECT and _USER_PHONE_EXPECT[u.id][1] == "text"
    ),
)
async def dm_phone_text_input(message: Message, bot: Bot) -> None:
    """Приём фразы или догадки игрока в ЛС во время раунда «Сломанного телефона»."""
    if not message.from_user or not message.text:
        return
    uid = message.from_user.id
    exp = _USER_PHONE_EXPECT.get(uid)
    if not exp or exp[1] != "text":
        return
    game = _ACTIVE_PHONE.get(exp[0])
    if not game or game.phase != "playing":
        _USER_PHONE_EXPECT.pop(uid, None)
        return

    phrase = message.text.strip().replace("\n", " ")
    if len(phrase) < 3:
        await message.reply("❌ Напишите фразу подлиннее (хотя бы 3 символа)!")
        return
    if len(phrase) > 100:
        phrase = phrase[:97] + "…"

    ok = await _record_step_submission(bot, game, uid, PHONE_TEXT_SECONDS, text=phrase)
    if ok:
        await message.reply(f"✅ <b>Принято:</b> «{esc(phrase)}»!\nОжидайте остальных игроков...")


@router.message(
    F.chat.type == ChatType.PRIVATE,
    F.photo | F.document,
    F.from_user.func(
        lambda u: u is not None and u.id in _USER_PHONE_EXPECT and _USER_PHONE_EXPECT[u.id][1] == "draw"
    ),
)
async def dm_phone_photo_fallback(message: Message, bot: Bot) -> None:
    """Запасной приём фото-рисунка в ЛС во время шага рисования «Сломанного телефона»."""
    if not message.from_user:
        return
    uid = message.from_user.id
    exp = _USER_PHONE_EXPECT.get(uid)
    if not exp or exp[1] != "draw":
        return
    game = _ACTIVE_PHONE.get(exp[0])
    if not game or game.phase != "playing":
        _USER_PHONE_EXPECT.pop(uid, None)
        return

    file_id: str | None = None
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        file_id = message.document.file_id
    else:
        return

    ok = await _record_step_submission(bot, game, uid, PHONE_DRAW_SECONDS, file_id=file_id)
    if ok:
        await message.reply("✅ <b>Ваш рисунок принят!</b> Ожидайте следующего раунда...")
