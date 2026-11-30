"""Полноценная игра «Мафия» (!мафия, !стоп мафия) с секретными ролями в ЛС, ночной блокировкой чата и предвыдачей ролей."""

from __future__ import annotations

import asyncio
import logging
import random
import secrets
from collections import Counter
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import BaseFilter
from aiogram.types import (
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    User,
)

from config import Config
from database.db import Database
from services.permissions import has_permission, is_chat_owner
from utils.command_filter import PrefixCommand
from utils.constants import MAFIA_ROLES
from utils.formatting import esc, format_coins, user_mention

logger = logging.getLogger(__name__)
router = Router(name="mafia")

MIN_MAFIA_PLAYERS = 4
MAX_MAFIA_PLAYERS = 16
MAFIA_LOBBY_SECONDS = 60     # 1 минута на набор игроков (по ТЗ)
MAFIA_NIGHT_SECONDS = 40     # 40 секунд на ночные ходы в ЛС
MAFIA_DAY_SECONDS = 45       # 45 секунд на дневное обсуждение
MAFIA_VOTE_SECONDS = 30      # 30 секунд на дневное голосование

MAFIA_WIN_COINS = 150
MAFIA_WIN_XP = 5
MAFIA_PARTICIPATION_COINS = 25

_NIGHT_LOCK_PERMISSIONS = ChatPermissions(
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

_DEFAULT_UNLOCK_PERMISSIONS = ChatPermissions(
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

MAFIA_RULES_TEXT = (
    "📜 <b>Правила игры «Мафия» SchoolVips:</b>\n"
    "• <b>Набор:</b> 1 минута (минимум 4 игрока). Бот присылает каждому секретную роль в <b>личные сообщения</b>.\n"
    "• <b>🌙 Ночь:</b> чат <b>закрывается</b> (писать нельзя!). Активные роли делают выбор в ЛС бота:\n"
    "  — 🎩🔪 <b>Мафия / Дон</b> выбирает жертву;\n"
    "  — 💉 <b>Доктор</b> лечит одного игрока (нельзя одного дважды подряд; себя — 1 раз за игру);\n"
    "  — 🕵️ <b>Комиссар</b> проверяет игрока на причастность к преступникам;\n"
    "  — 💋 <b>Красотка</b> (от 6 игр.) блокирует ночной ход выбранного игрока;\n"
    "  — 🪓 <b>Маньяк</b> (от 7 игр.) охотится сам за себя.\n"
    "• <b>☀️ День:</b> чат открывается, живые обсуждают итоги ночи и на суде Линча голосуют, кого изгнать.\n"
    "• <b>🏆 Победа:</b> мирные побеждают, выгнав всех преступников; мафия — когда её не меньше остальных; маньяк — оставшись последним.\n"
    f"• <b>💰 Награда победителям:</b> +{MAFIA_WIN_COINS} SV и +{MAFIA_WIN_XP} XP каждому!"
)


@dataclass
class MafiaPlayer:
    user_id: int
    full_name: str
    role: str = "citizen"
    alive: bool = True


@dataclass
class MafiaGame:
    game_id: str
    chat_id: int
    creator_id: int
    lobby_msg_id: int = 0
    phase: str = "lobby"  # lobby, night, day, vote, finished, cancelled
    day_number: int = 0
    players: dict[int, MafiaPlayer] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    saved_permissions: ChatPermissions | None = None
    chat_locked: bool = False
    # Ночные действия текущего раунда: actor_id -> target_id
    night_actions: dict[int, int] = field(default_factory=dict)
    expected_night_actors: set[int] = field(default_factory=set)
    last_healed_id: int | None = None
    doctor_self_healed: bool = False
    # Дневное голосование: voter_id -> target_id (0 = пропуск)
    day_votes: dict[int, int] = field(default_factory=dict)
    vote_msg_id: int = 0
    # События управления фазами
    phase_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None


_ACTIVE_GAMES: dict[int, MafiaGame] = {}    # chat_id -> MafiaGame
_GAMES_BY_ID: dict[str, MafiaGame] = {}     # game_id -> MafiaGame


# ==============================================================================
# Чистые функции распределения ролей и условий победы (удобно для юнит-тестов)
# ==============================================================================
def build_role_pool(num_players: int) -> list[str]:
    """Сформировать сбалансированный набор ролей по числу участников."""
    if num_players <= 4:
        return ["mafia", "doctor", "sheriff", "citizen"][:num_players]
    if num_players == 5:
        return ["mafia", "doctor", "sheriff", "citizen", "citizen"]
    if num_players == 6:
        return ["don", "mafia", "doctor", "sheriff", "beauty", "citizen"]
    if num_players == 7:
        return ["don", "mafia", "doctor", "sheriff", "beauty", "maniac", "citizen"]

    # 8+ игроков
    mafia_total = max(2, num_players // 4)
    pool = ["don"] + ["mafia"] * (mafia_total - 1) + ["doctor", "sheriff", "beauty", "maniac"]
    while len(pool) < num_players:
        pool.append("citizen")
    return pool[:num_players]


def assign_mafia_roles(
    player_ids: list[int], preset_roles: dict[int, str] | None = None
) -> dict[int, str]:
    """
    Распределить роли с учётом предварительной выдачи владельца беседы.
    Гарантирует, что все предвыданные роли учтены и в партии есть хотя бы 1 злодей.
    """
    presets = preset_roles or {}
    pool = build_role_pool(len(player_ids))
    assigned: dict[int, str] = {}
    remaining_players: list[int] = []

    # 1. Сначала применяем предвыдачу ролей от владельца (если игрок участвует и роль валидна)
    for uid in player_ids:
        pre = presets.get(uid)
        if pre and pre in MAFIA_ROLES:
            assigned[uid] = pre
            if pre in pool:
                pool.remove(pre)
            elif "citizen" in pool:
                pool.remove("citizen")
            elif pool:
                pool.pop()
        else:
            remaining_players.append(uid)

    # 2. Остальные роли перемешиваем и выдаём оставшимся участникам
    random.shuffle(pool)
    for uid, role in zip(remaining_players, pool):
        assigned[uid] = role

    # 3. Страховка: если после кастомной предвыдачи вообще нет мафии/маньяка, делаем 1 случайного не-пресетного мафией
    has_evil = any(r in ("mafia", "don", "maniac") for r in assigned.values())
    if not has_evil and player_ids:
        candidates = remaining_players or player_ids
        assigned[random.choice(candidates)] = "mafia"

    return assigned


def check_mafia_victory(players: dict[int, MafiaPlayer]) -> str | None:
    """
    Проверить завершение партии.
    Возвращает 'town', 'mafia', 'maniac' или None (игра продолжается).
    """
    alive = [p for p in players.values() if p.alive]
    mafia_alive = [p for p in alive if p.role in ("mafia", "don")]
    maniac_alive = [p for p in alive if p.role == "maniac"]
    town_alive = [p for p in alive if p.role not in ("mafia", "don", "maniac")]

    if not mafia_alive and not maniac_alive:
        return "town"
    if maniac_alive and not mafia_alive and len(town_alive) <= 1:
        return "maniac"
    if mafia_alive and not maniac_alive and len(mafia_alive) >= len(town_alive):
        return "mafia"
    if mafia_alive and maniac_alive and len(town_alive) == 0 and len(mafia_alive) >= len(maniac_alive):
        return "mafia"
    return None


# ==============================================================================
# Фильтр ночной тишины и молчания выбывших игроков
# ==============================================================================
class IsMafiaSilencedMessage(BaseFilter):
    """Удалять сообщения в чате во время ночи Мафии и от выбывших (убитых) игроков."""

    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.from_user.is_bot:
            return False
        game = _ACTIVE_GAMES.get(message.chat.id)
        if not game or game.phase not in ("night", "day", "vote"):
            return False

        # Команду экстренной остановки никогда не блокируем
        if message.text and message.text.strip().lower().startswith("!стоп мафия"):
            return False

        # Ночью никто не может писать в чат!
        if game.phase == "night":
            return True

        # Днём и на голосовании убитые игроки (призраки) писать не могут
        player = game.players.get(message.from_user.id)
        if player is not None and not player.alive:
            return True

        return False


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    IsMafiaSilencedMessage(),
)
async def on_mafia_silenced_message(message: Message, bot: Bot) -> None:
    """Тихо удалить сообщение, отправленное ночью или выбывшим игроком."""
    try:
        await bot.delete_message(chat_id=message.chat.id, message_id=message.message_id)
    except TelegramAPIError:
        pass


# ==============================================================================
# Вспомогательные функции управления чатом и UI
# ==============================================================================
async def _lock_chat(bot: Bot, game: MafiaGame) -> None:
    if game.chat_locked:
        return
    try:
        if game.saved_permissions is None:
            chat = await bot.get_chat(game.chat_id)
            if chat.permissions is not None and chat.permissions.can_send_messages is True:
                game.saved_permissions = chat.permissions
            else:
                game.saved_permissions = _DEFAULT_UNLOCK_PERMISSIONS
        await bot.set_chat_permissions(
            chat_id=game.chat_id,
            permissions=_NIGHT_LOCK_PERMISSIONS,
            use_independent_chat_permissions=True,
        )
        game.chat_locked = True
    except TelegramAPIError as exc:
        logger.warning("Не удалось закрыть права чата %s на ночь Мафии: %s", game.chat_id, exc)


async def _unlock_chat(bot: Bot, game: MafiaGame, force: bool = False) -> None:
    if not game.chat_locked and not force:
        return
    perms = game.saved_permissions or _DEFAULT_UNLOCK_PERMISSIONS
    # Гарантируем, что право отправки сообщений обязательно включено при разблокировке!
    if perms.can_send_messages is not True:
        perms = _DEFAULT_UNLOCK_PERMISSIONS
    try:
        await bot.set_chat_permissions(
            chat_id=game.chat_id,
            permissions=perms,
            use_independent_chat_permissions=True,
        )
    except TelegramAPIError as exc:
        logger.warning("Повторная разблокировка чата %s со стандартными правами: %s", game.chat_id, exc)
        try:
            await bot.set_chat_permissions(
                chat_id=game.chat_id,
                permissions=_DEFAULT_UNLOCK_PERMISSIONS,
                use_independent_chat_permissions=True,
            )
        except TelegramAPIError as exc2:
            logger.error("Не удалось разблокировать чат %s после Мафии: %s", game.chat_id, exc2)
    finally:
        game.chat_locked = False


def _cleanup_game(game: MafiaGame) -> None:
    if _ACTIVE_GAMES.get(game.chat_id) is game:
        _ACTIVE_GAMES.pop(game.chat_id, None)
    _GAMES_BY_ID.pop(game.game_id, None)


def _render_lobby_text(game: MafiaGame, seconds_left: int = MAFIA_LOBBY_SECONDS) -> str:
    if game.order:
        plist = "\n".join(
            f"  {i}. {user_mention(game.players[uid].user_id, game.players[uid].full_name)}"
            for i, uid in enumerate(game.order, start=1)
        )
    else:
        plist = "  <i>Пока никто не присоединился</i>"

    return (
        f"🎭 <b>Набор в игру «Мафия» открыт!</b>\n\n"
        f"{MAFIA_RULES_TEXT}\n\n"
        f"👥 <b>Участники ({len(game.order)}/{MAX_MAFIA_PLAYERS}, минимум {MIN_MAFIA_PLAYERS}):</b>\n"
        f"{plist}\n\n"
        f"⏳ На набор даётся: <b>{seconds_left} сек.</b>\n"
        f"<i>⚠️ Чтобы бот мог прислать вашу секретную роль, у вас должен быть открыт диалог с ботом в ЛС (/start).</i>"
    )


def _build_lobby_keyboard(game: MafiaGame, bot_username: str | None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="🎭 Присоединиться", callback_data=f"maf:join:{game.game_id}"),
            InlineKeyboardButton(text="🚪 Выйти", callback_data=f"maf:leave:{game.game_id}"),
        ]
    ]
    if bot_username:
        rows.append([
            InlineKeyboardButton(
                text="💬 Открыть ЛС бота и войти",
                url=f"https://t.me/{bot_username}?start=mafia_{game.chat_id}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="▶️ Начать сейчас", callback_data=f"maf:go:{game.game_id}"),
        InlineKeyboardButton(text="❌ Отменить", callback_data=f"maf:stop:{game.game_id}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def join_mafia_from_deeplink(
    bot: Bot, db: Database, chat_id: int, user: User
) -> str:
    """Присоединить игрока к активному лобби Мафии при переходе по deep-link /start mafia_<chat_id>."""
    game = _ACTIVE_GAMES.get(chat_id)
    if not game or game.phase != "lobby":
        return "ℹ️ Сейчас в этой беседе нет активного набора в игру «Мафия»."
    if user.id in game.players:
        return "✅ Вы уже записаны в ближайшую игру «Мафия»! Вернитесь в беседу и ждите старта."
    if len(game.order) >= MAX_MAFIA_PLAYERS:
        return f"❌ В лобби уже максимум участников ({MAX_MAFIA_PLAYERS})."

    await db.ensure_member(chat_id, user.id)
    game.players[user.id] = MafiaPlayer(user_id=user.id, full_name=user.full_name)
    game.order.append(user.id)

    me = await bot.get_me()
    try:
        await bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.lobby_msg_id,
            text=_render_lobby_text(game),
            reply_markup=_build_lobby_keyboard(game, me.username),
        )
    except TelegramAPIError:
        pass
    return (
        "🎭 <b>Вы успешно присоединились к игре «Мафия»!</b>\n"
        "Возвращайтесь в беседу — когда игра начнётся, я пришлю вам вашу секретную роль прямо сюда!"
    )


def _render_vote_view(game: MafiaGame) -> tuple[str, InlineKeyboardMarkup]:
    alive = [game.players[uid] for uid in game.order if game.players[uid].alive]
    vote_counts = Counter(game.day_votes.values())

    lines = [
        f"⚖️ <b>День {game.day_number} — Голосование (Суд Линча)</b>\n",
        "Выберите игрока, которого город должен изгнать (или пропустите голосование):\n",
    ]
    rows: list[list[InlineKeyboardButton]] = []
    for p in alive:
        cnt = vote_counts.get(p.user_id, 0)
        badge = f" ({cnt} 🗳)" if cnt else ""
        rows.append([
            InlineKeyboardButton(
                text=f"👤 {p.full_name[:28]}{badge}",
                callback_data=f"maf:vote:{game.game_id}:{p.user_id}",
            )
        ])

    skip_cnt = vote_counts.get(0, 0)
    skip_badge = f" ({skip_cnt} 🗳)" if skip_cnt else ""
    rows.append([
        InlineKeyboardButton(
            text=f"🤷 Пропустить (никого не казнить){skip_badge}",
            callback_data=f"maf:vote:{game.game_id}:0",
        )
    ])

    voted_cnt = len(game.day_votes)
    lines.append(f"🗳 Проголосовали: <b>{voted_cnt}/{len(alive)}</b> • Время: <b>{MAFIA_VOTE_SECONDS} сек.</b>")
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


# ==============================================================================
# Основной цикл игры «Мафия»
# ==============================================================================
async def _send_night_prompts(bot: Bot, game: MafiaGame) -> None:
    """Отправить в ЛС всем живым активным ролям кнопки выбора ночной цели."""
    game.night_actions.clear()
    game.expected_night_actors.clear()

    alive = [game.players[uid] for uid in game.order if game.players[uid].alive]

    for actor in alive:
        role_info = MAFIA_ROLES[actor.role]
        if not role_info.night_prompt:
            continue

        # Формируем допустимые цели для каждой роли
        if actor.role in ("mafia", "don"):
            targets = [p for p in alive if p.role not in ("mafia", "don")]
        elif actor.role == "doctor":
            targets = [
                p
                for p in alive
                if p.user_id != game.last_healed_id
                and not (p.user_id == actor.user_id and game.doctor_self_healed)
            ]
        else:
            # Комиссар, Красотка, Маньяк — любой живой кроме себя
            targets = [p for p in alive if p.user_id != actor.user_id]

        if not targets:
            continue

        rows = [
            [
                InlineKeyboardButton(
                    text=f"🎯 {t.full_name[:30]}" + (" (себя)" if t.user_id == actor.user_id else ""),
                    callback_data=f"maf:act:{game.game_id}:{t.user_id}",
                )
            ]
            for t in targets
        ]
        try:
            await bot.send_message(
                chat_id=actor.user_id,
                text=(
                    f"🌙 <b>Ночь {game.day_number} — Ваш ход ({role_info.emoji} {esc(role_info.name)})</b>\n\n"
                    f"{role_info.night_prompt}\n"
                    f"⏳ У вас есть <b>{MAFIA_NIGHT_SECONDS} сек.</b>"
                ),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
            game.expected_night_actors.add(actor.user_id)
        except TelegramAPIError:
            # Если игрок закрыл ЛС в процессе игры — не вешаем ночь в ожидании его хода
            pass


def format_sheriff_check_result(target_p: MafiaPlayer) -> str:
    """Сформировать точный, неискажённый результат проверки Комиссара с истинной ролью игрока."""
    r = MAFIA_ROLES[target_p.role]
    if target_p.role in ("mafia", "don"):
        side = "🔴 <b>ПРЕСТУПНИК (Команда Мафии)!</b>"
    elif target_p.role == "maniac":
        side = "🟣 <b>ОПАСНЫЙ ОДИНОЧКА (Маньяк)!</b>"
    else:
        side = "🟢 <b>На стороне города (не мафия)</b>"

    return (
        f"🕵️ <b>Результат ночной проверки:</b>\n"
        f"👤 Игрок: <b>{esc(target_p.full_name)}</b>\n"
        f"🎭 Точная роль: {r.emoji} <b>{esc(r.name)}</b>\n"
        f"📌 Статус: {side}"
    )


async def _resolve_night(bot: Bot, game: MafiaGame) -> str:
    """Разрешить все ночные ходы в правильном приоритете и вернуть утреннюю сводку."""
    alive_ids = {uid for uid, p in game.players.items() if p.alive}

    # 1. Красотка блокирует ночное действие цели
    blocked_id: int | None = None
    for uid in alive_ids:
        if game.players[uid].role == "beauty" and uid in game.night_actions:
            blocked_id = game.night_actions[uid]
            try:
                await bot.send_message(
                    chat_id=blocked_id,
                    text="💋 Этой ночью вас отвлекла Красотка — ваше ночное действие было сорвано!",
                )
            except TelegramAPIError:
                pass
            break

    # 2. Доктор лечит цель (если сам не заблокирован Красоткой)
    healed_id: int | None = None
    for uid in alive_ids:
        if game.players[uid].role == "doctor" and uid in game.night_actions:
            if uid != blocked_id:
                healed_id = game.night_actions[uid]
                game.last_healed_id = healed_id
                if healed_id == uid:
                    game.doctor_self_healed = True
            break
    if healed_id is None:
        game.last_healed_id = None

    # 3. Комиссар проверяет цель (если не заблокирован; поддерживаем всех живых комиссаров)
    for uid in alive_ids:
        if game.players[uid].role == "sheriff" and uid in game.night_actions:
            if uid != blocked_id:
                tid = game.night_actions[uid]
                target_p = game.players.get(tid)
                if target_p:
                    try:
                        await bot.send_message(
                            chat_id=uid,
                            text=format_sheriff_check_result(target_p),
                        )
                    except TelegramAPIError:
                        pass

    # 4. Ход Мафии (приоритет у Дона; если мафиози заблокирован — его голос не считается)
    mafia_target: int | None = None
    don_target: int | None = None
    mafia_votes: list[int] = []
    for uid in alive_ids:
        p = game.players[uid]
        if p.role in ("mafia", "don") and uid in game.night_actions and uid != blocked_id:
            if p.role == "don":
                don_target = game.night_actions[uid]
            mafia_votes.append(game.night_actions[uid])

    if don_target is not None:
        mafia_target = don_target
    elif mafia_votes:
        mafia_target = Counter(mafia_votes).most_common(1)[0][0]

    # 5. Ход Маньяка (если есть и не заблокирован)
    maniac_target: int | None = None
    for uid in alive_ids:
        if game.players[uid].role == "maniac" and uid in game.night_actions and uid != blocked_id:
            maniac_target = game.night_actions[uid]
            break

    # 6. Итоги покушений с учётом лечения Доктора
    deaths: list[tuple[MafiaPlayer, str]] = []
    saved_by_doc = False

    for tid, cause in ((mafia_target, "от рук мафии 🔪"), (maniac_target, "от рук маньяка 🪓")):
        if tid is None:
            continue
        victim = game.players.get(tid)
        if not victim or not victim.alive:
            continue
        if tid == healed_id:
            saved_by_doc = True
            continue
        victim.alive = False
        deaths.append((victim, cause))

    lines = [f"🌅 <b>Наступило утро (День {game.day_number})! Чат открыт.</b>\n"]
    if deaths:
        for victim, cause in deaths:
            r = MAFIA_ROLES[victim.role]
            lines.append(
                f"💀 Ночью погиб(ла) {user_mention(victim.user_id, victim.full_name)} ({cause}).\n"
                f"   └ Его(её) роль: {r.emoji} <b>{esc(r.name)}</b>"
            )
    else:
        if saved_by_doc:
            lines.append("💉 <b>Чудо!</b> Этой ночью никто не погиб — Доктор вовремя спас жертву!")
        else:
            lines.append("🕊 <b>Тихая ночь!</b> На рассвете все проснулись живыми и невредимыми.")

    alive_now = [game.players[uid] for uid in game.order if game.players[uid].alive]
    alive_str = ", ".join(user_mention(p.user_id, p.full_name) for p in alive_now)
    lines.append(f"\n👥 В живых ({len(alive_now)}): {alive_str}")
    return "\n".join(lines)


async def _announce_victory(bot: Bot, db: Database, game: MafiaGame, winner_team: str) -> None:
    """Огласить победителей, раскрыть все роли и начислить награды SV + XP."""
    game.phase = "finished"
    await _unlock_chat(bot, game, force=True)

    headers = {
        "town": "🏆 <b>ПОБЕДА МИРНЫХ ЖИТЕЛЕЙ!</b>\nГород очищен от преступников!",
        "mafia": "🎩🔪 <b>ПОБЕДА МАФИИ!</b>\nМафия взяла контроль над всем городом!",
        "maniac": "🪓 <b>ПОБЕДА МАНЬЯКА!</b>\nВ городе не осталось никого, кто мог бы его остановить!",
    }

    role_lines: list[str] = []
    for uid in game.order:
        p = game.players[uid]
        r = MAFIA_ROLES[p.role]
        won = r.team == winner_team
        if won:
            await db.add_balance(game.chat_id, p.user_id, MAFIA_WIN_COINS)
            await db.add_xp(game.chat_id, p.user_id, MAFIA_WIN_XP)
            reward_str = f" (+{MAFIA_WIN_COINS} SV, +{MAFIA_WIN_XP} XP)"
        else:
            await db.add_balance(game.chat_id, p.user_id, MAFIA_PARTICIPATION_COINS)
            reward_str = f" (+{MAFIA_PARTICIPATION_COINS} SV)"

        status_icon = "🏅" if won else ("🕊" if p.alive else "💀")
        role_lines.append(
            f"{status_icon} {user_mention(p.user_id, p.full_name)} — "
            f"{r.emoji} <b>{esc(r.name)}</b><i>{reward_str}</i>"
        )

    await bot.send_message(
        chat_id=game.chat_id,
        text=(
            f"🎭 <b>Игра «Мафия» завершена!</b>\n\n"
            f"{headers.get(winner_team, '🏆 Игра окончена!')}\n\n"
            f"📋 <b>Истинные роли участников:</b>\n" + "\n".join(role_lines)
        ),
    )


async def _run_mafia_lifecycle(bot: Bot, db: Database, game: MafiaGame) -> None:
    """Полный асинхронный цикл партии в Мафию с гарантированной разблокировкой чата в finally."""
    try:
        # ---- ФАЗА 0: НАБОР ИГРОКОВ (60 секунд с напоминанием на 30с) ----
        game.phase_event.clear()
        try:
            await asyncio.wait_for(game.phase_event.wait(), timeout=MAFIA_LOBBY_SECONDS // 2)
        except asyncio.TimeoutError:
            if game.phase == "lobby":
                me = await bot.get_me()
                try:
                    await bot.edit_message_text(
                        chat_id=game.chat_id,
                        message_id=game.lobby_msg_id,
                        text=_render_lobby_text(game, seconds_left=MAFIA_LOBBY_SECONDS // 2),
                        reply_markup=_build_lobby_keyboard(game, me.username),
                    )
                except TelegramAPIError:
                    pass
                try:
                    await bot.send_message(
                        chat_id=game.chat_id,
                        text=f"⏳ До старта игры <b>«Мафия»</b> осталось <b>30 секунд</b>! Участников: <b>{len(game.order)}</b>.",
                    )
                except TelegramAPIError:
                    pass
                try:
                    await asyncio.wait_for(game.phase_event.wait(), timeout=MAFIA_LOBBY_SECONDS // 2)
                except asyncio.TimeoutError:
                    pass

        if game.phase == "cancelled":
            return

        if len(game.order) < MIN_MAFIA_PLAYERS:
            game.phase = "cancelled"
            try:
                await bot.edit_message_text(
                    chat_id=game.chat_id,
                    message_id=game.lobby_msg_id,
                    text=(
                        f"❌ <b>Игра «Мафия» отменена!</b>\n"
                        f"Собралось слишком мало игроков ({len(game.order)} из минимума {MIN_MAFIA_PLAYERS})."
                    ),
                )
            except TelegramAPIError:
                pass
            return

        # ---- СТАРТ: РАЗДАЧА РОЛЕЙ (с учётом предвыдачи владельца!) ----
        presets = await db.get_mafia_preset_roles(game.chat_id)
        assigned = assign_mafia_roles(game.order, preset_roles=presets)
        used_preset_uids = [uid for uid in game.order if uid in presets]
        if used_preset_uids:
            await db.clear_mafia_preset_roles_for_users(game.chat_id, used_preset_uids)

        for uid, role_key in assigned.items():
            game.players[uid].role = role_key

        # Закрываем кнопки лобби
        try:
            await bot.edit_message_reply_markup(
                chat_id=game.chat_id, message_id=game.lobby_msg_id, reply_markup=None
            )
        except TelegramAPIError:
            pass

        # Список мафии для союзников
        mafia_members = [
            game.players[uid]
            for uid in game.order
            if game.players[uid].role in ("mafia", "don")
        ]

        # Секретно рассылаем каждому участнику его роль и задачу в ЛС
        dm_failed: list[str] = []
        for uid in game.order:
            p = game.players[uid]
            r = MAFIA_ROLES[p.role]
            allies_line = ""
            if p.role in ("mafia", "don") and len(mafia_members) > 1:
                mates = ", ".join(
                    f"{MAFIA_ROLES[m.role].emoji} {esc(m.full_name)}"
                    for m in mafia_members
                    if m.user_id != uid
                )
                allies_line = f"\n🤝 <b>Ваши союзники по мафии:</b> {mates}"

            try:
                await bot.send_message(
                    chat_id=uid,
                    text=(
                        f"🎭 <b>Игра «Мафия» началась!</b>\n\n"
                        f"Ваша секретная роль: {r.emoji} <b>{esc(r.name)}</b>\n"
                        f"🎯 <b>Задача:</b> {esc(r.goal)}{allies_line}\n\n"
                        f"🤫 <i>Держите свою роль в тайне от других игроков!</i>"
                    ),
                )
            except TelegramAPIError:
                dm_failed.append(esc(p.full_name))

        role_counts = Counter(game.players[uid].role for uid in game.order)
        composition = ", ".join(
            f"{MAFIA_ROLES[k].emoji} {MAFIA_ROLES[k].name} ×{v}"
            for k, v in role_counts.items()
        )
        warn_dm = (
            f"\n⚠️ <i>Не удалось написать в ЛС: {', '.join(dm_failed)} (нажмите /start у бота в ЛС!).</i>"
            if dm_failed
            else ""
        )
        await bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"🎬 <b>Игра «Мафия» начинается!</b> ({len(game.order)} игроков)\n"
                f"🎭 Роли в городе: <i>{composition}</i>\n"
                f"📩 Все роли отправлены участникам в личные сообщения!{warn_dm}"
            ),
        )
        await asyncio.sleep(3)

        # ---- ОСНОВНОЙ ЦИКЛ: НОЧЬ -> УТРО -> ДЕНЬ -> ГОЛОСОВАНИЕ ----
        while game.phase not in ("cancelled", "finished"):
            game.day_number += 1

            # --- 🌙 НОЧЬ ---
            game.phase = "night"
            await _lock_chat(bot, game)
            await bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"🌃 <b>Ночь {game.day_number}. Город засыпает...</b>\n"
                    f"🔪 Мафия выходит на охоту! На время ночи чат <b>закрыт</b>.\n"
                    f"📩 Активные роли — сделайте свой выбор в <b>личных сообщениях</b> у бота ({MAFIA_NIGHT_SECONDS} сек.)!"
                ),
            )
            game.phase_event.clear()
            await _send_night_prompts(bot, game)

            if game.expected_night_actors:
                try:
                    await asyncio.wait_for(game.phase_event.wait(), timeout=MAFIA_NIGHT_SECONDS)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(5)

            if game.phase == "cancelled":
                return

            # --- 🌅 УТРО И РАЗБЛОКИРОВКА ЧАТА ---
            morning_summary = await _resolve_night(bot, game)
            game.phase = "day"
            await _unlock_chat(bot, game, force=True)
            await bot.send_message(chat_id=game.chat_id, text=morning_summary)

            winner = check_mafia_victory(game.players)
            if winner:
                await _announce_victory(bot, db, game, winner)
                return

            # --- ☀️ ДНЕВНОЕ ОБСУЖДЕНИЕ ---
            game.phase_event.clear()
            day_kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="🗳 Перейти к голосованию",
                            callback_data=f"maf:govote:{game.game_id}",
                        )
                    ]
                ]
            )
            await bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"☀️ <b>Обсуждение ({MAFIA_DAY_SECONDS} сек.)</b>\n"
                    f"Обсудите, кто может быть мафией! Затем начнётся городской суд."
                ),
                reply_markup=day_kb,
            )
            try:
                await asyncio.wait_for(game.phase_event.wait(), timeout=MAFIA_DAY_SECONDS)
            except asyncio.TimeoutError:
                pass

            if game.phase == "cancelled":
                return

            # --- ⚖️ ГОЛОСОВАНИЕ (СУД ЛИНЧА) ---
            game.phase = "vote"
            game.day_votes.clear()
            game.phase_event.clear()
            v_text, v_kb = _render_vote_view(game)
            v_msg = await bot.send_message(chat_id=game.chat_id, text=v_text, reply_markup=v_kb)
            game.vote_msg_id = v_msg.message_id

            try:
                await asyncio.wait_for(game.phase_event.wait(), timeout=MAFIA_VOTE_SECONDS)
            except asyncio.TimeoutError:
                pass

            if game.phase == "cancelled":
                return

            # Убираем кнопки голосования и подводим итог
            try:
                await bot.edit_message_reply_markup(
                    chat_id=game.chat_id, message_id=game.vote_msg_id, reply_markup=None
                )
            except TelegramAPIError:
                pass

            if not game.day_votes:
                await bot.send_message(
                    chat_id=game.chat_id,
                    text="🤷 Никто не проголосовал — сегодня город никого не казнил.",
                )
            else:
                tally = Counter(game.day_votes.values())
                ranked = tally.most_common(2)
                top_target, top_votes = ranked[0]
                is_tie = len(ranked) > 1 and ranked[1][1] == top_votes

                if is_tie or top_target == 0:
                    await bot.send_message(
                        chat_id=game.chat_id,
                        text="⚖️ Голоса разделились или большинство воздержалось — сегодня никто не изгнан!",
                    )
                else:
                    lynched = game.players[top_target]
                    lynched.alive = False
                    lr = MAFIA_ROLES[lynched.role]
                    await bot.send_message(
                        chat_id=game.chat_id,
                        text=(
                            f"⚖️ <b>Город вынес приговор!</b>\n\n"
                            f"По итогам голосования ({top_votes} 🗳) изгнан(а) "
                            f"{user_mention(lynched.user_id, lynched.full_name)}.\n"
                            f"🎭 Истинная роль: {lr.emoji} <b>{esc(lr.name)}</b>"
                        ),
                    )

            winner = check_mafia_victory(game.players)
            if winner:
                await _announce_victory(bot, db, game, winner)
                return

            await asyncio.sleep(3)

    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("Ошибка во время партии Мафии в чате %s: %s", game.chat_id, exc)
        try:
            await bot.send_message(
                chat_id=game.chat_id,
                text="⚠️ Игра «Мафия» была прервана из-за технической ошибки. Чат разблокирован.",
            )
        except TelegramAPIError:
            pass
    finally:
        await _unlock_chat(bot, game, force=True)
        _cleanup_game(game)


# ==============================================================================
# Команды !мафия и !стоп мафия + callback-кнопки
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп мафия", "отменить мафию"),
)
async def cmd_stop_mafia(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """Аварийно остановить текущую игру Мафия (создатель игры, админ или владелец)."""
    if not message.from_user:
        return
    game = _ACTIVE_GAMES.get(message.chat.id)
    if not game:
        await message.reply("ℹ️ Сейчас в беседе нет активной игры «Мафия».")
        return

    is_allowed = (
        message.from_user.id == game.creator_id
        or await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id)
        or await has_permission(bot, db, config, message.chat.id, message.from_user.id, "can_mute")
    )
    if not is_allowed:
        await message.reply("❌ Остановить игру может её инициатор, модератор или владелец беседы.")
        return

    game.phase = "cancelled"
    game.phase_event.set()
    if game.task and not game.task.done():
        game.task.cancel()
    await _unlock_chat(bot, game, force=True)
    _cleanup_game(game)
    await message.reply("🛑 Игра «Мафия» остановлена, чат открыт!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("мафия", "mafia"),
)
async def cmd_start_mafia(message: Message, bot: Bot, db: Database) -> None:
    """Запустить набор игроков в игру «Мафия» (!мафия)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if message.chat.id in _ACTIVE_GAMES:
        await message.reply("🎭 В беседе уже идёт игра «Мафия»! (Остановить: <code>!стоп мафия</code>)")
        return

    gid = secrets.token_hex(4)
    game = MafiaGame(
        game_id=gid,
        chat_id=message.chat.id,
        creator_id=message.from_user.id,
    )

    # Автоматически пробуем записать инициатора, если у него открыто ЛС с ботом
    try:
        await bot.send_message(
            chat_id=message.from_user.id,
            text="🎭 Вы запустили игру «Мафия» и автоматически записаны в участники! Ожидайте старта.",
        )
        game.players[message.from_user.id] = MafiaPlayer(
            user_id=message.from_user.id,
            full_name=message.from_user.full_name,
        )
        game.order.append(message.from_user.id)
    except TelegramAPIError:
        pass

    me = await bot.get_me()
    sent = await message.reply(
        _render_lobby_text(game, seconds_left=MAFIA_LOBBY_SECONDS),
        reply_markup=_build_lobby_keyboard(game, me.username),
    )
    game.lobby_msg_id = sent.message_id

    _ACTIVE_GAMES[message.chat.id] = game
    _GAMES_BY_ID[gid] = game
    game.task = asyncio.create_task(_run_mafia_lifecycle(bot, db, game), name=f"mafia_{gid}")


@router.callback_query(F.data.startswith("maf:"))
async def cb_mafia(callback: CallbackQuery, bot: Bot, db: Database, config: Config) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return

    action = parts[1]
    gid = parts[2]
    game = _GAMES_BY_ID.get(gid)
    if not game:
        await callback.answer("🎭 Эта партия Мафии уже завершена.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    uid = callback.from_user.id

    # --- Присоединиться к лобби ---
    if action == "join":
        if game.phase != "lobby":
            await callback.answer("🎭 Набор уже закрыт — игра идёт!", show_alert=True)
            return
        if uid in game.players:
            await callback.answer("✅ Вы уже в списке участников!", show_alert=True)
            return
        if len(game.order) >= MAX_MAFIA_PLAYERS:
            await callback.answer(f"❌ Набрано максимум игроков ({MAX_MAFIA_PLAYERS}).", show_alert=True)
            return

        # Проверяем, может ли бот написать пользователю в ЛС (нужно для секретной роли!)
        try:
            await bot.send_message(
                chat_id=uid,
                text="🎭 Вы присоединились к игре «Мафия»! Как только набор завершится, я пришлю сюда вашу секретную роль.",
            )
        except TelegramAPIError:
            await callback.answer(
                "❗ Сначала откройте личные сообщения с ботом (нажмите кнопку «💬 Открыть ЛС бота и войти» ниже и нажмите /start), чтобы я мог прислать вашу секретную роль!",
                show_alert=True,
            )
            return

        await db.ensure_member(game.chat_id, uid)
        game.players[uid] = MafiaPlayer(user_id=uid, full_name=callback.from_user.full_name)
        game.order.append(uid)

        me = await bot.get_me()
        try:
            await callback.message.edit_text(
                _render_lobby_text(game),
                reply_markup=_build_lobby_keyboard(game, me.username),
            )
        except TelegramBadRequest:
            pass
        await callback.answer("🎭 Вы в игре! Ждём остальных участников.")
        if len(game.order) >= MAX_MAFIA_PLAYERS:
            game.phase_event.set()
        return

    # --- Выйти из лобби ---
    if action == "leave":
        if game.phase != "lobby":
            await callback.answer("❌ Выйти из уже начавшейся партии нельзя!", show_alert=True)
            return
        if uid not in game.players:
            await callback.answer("Вы не записаны в игру.", show_alert=True)
            return
        game.players.pop(uid, None)
        if uid in game.order:
            game.order.remove(uid)
        me = await bot.get_me()
        try:
            await callback.message.edit_text(
                _render_lobby_text(game),
                reply_markup=_build_lobby_keyboard(game, me.username),
            )
        except TelegramBadRequest:
            pass
        await callback.answer("🚪 Вы вышли из набора.")
        return

    # --- Досрочный старт ---
    if action == "go":
        if game.phase != "lobby":
            await callback.answer("Игра уже идёт!", show_alert=True)
            return
        is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
        if uid != game.creator_id and not is_owner:
            await callback.answer("❌ Начать раньше может только инициатор или владелец.", show_alert=True)
            return
        if len(game.order) < MIN_MAFIA_PLAYERS:
            await callback.answer(
                f"❌ Нужно минимум {MIN_MAFIA_PLAYERS} игрока (сейчас {len(game.order)})!",
                show_alert=True,
            )
            return
        game.phase_event.set()
        await callback.answer("🎬 Запускаем Мафию!")
        return

    # --- Отмена набора ---
    if action == "stop":
        if game.phase != "lobby":
            await callback.answer("Для остановки идущей игры используйте !стоп мафия.", show_alert=True)
            return
        is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
        if uid != game.creator_id and not is_owner:
            await callback.answer("❌ Отменить набор может только инициатор или владелец.", show_alert=True)
            return
        game.phase = "cancelled"
        game.phase_event.set()
        _cleanup_game(game)
        try:
            await callback.message.edit_text("🚫 Набор в игру «Мафия» отменён.")
        except TelegramBadRequest:
            pass
        await callback.answer("Отменено.")
        return

    # --- Ускорить переход к голосованию днём ---
    if action == "govote":
        if game.phase != "day":
            await callback.answer()
            return
        is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
        if uid != game.creator_id and not is_owner:
            await callback.answer("❌ Перейти раньше может инициатор или владелец.", show_alert=True)
            return
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        game.phase_event.set()
        await callback.answer("⚖️ Переходим к голосованию!")
        return

    # --- Ночной ход в ЛС ---
    if action == "act" and len(parts) == 4:
        if game.phase != "night":
            await callback.answer("🌅 Ночь уже закончилась!", show_alert=True)
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except TelegramBadRequest:
                pass
            return
        actor = game.players.get(uid)
        if not actor or not actor.alive or uid not in game.expected_night_actors:
            await callback.answer("❌ Вы не можете совершить это действие.", show_alert=True)
            return

        target_id = int(parts[3])
        target_p = game.players.get(target_id)
        if not target_p or not target_p.alive:
            await callback.answer("❌ Цель недоступна.", show_alert=True)
            return

        game.night_actions[uid] = target_id
        try:
            await callback.message.edit_text(
                f"✅ Ваш ночной выбор принят: <b>{esc(target_p.full_name)}</b>.\n"
                f"<i>Ожидайте наступления утра в беседе!</i>"
            )
        except TelegramBadRequest:
            pass
        await callback.answer("Выбор принят! 🌙")

        # Если все активные роли сделали ход — завершаем ночь сразу!
        if game.expected_night_actors.issubset(game.night_actions.keys()):
            game.phase_event.set()
        return

    # --- Дневное голосование (Суд Линча) ---
    if action == "vote" and len(parts) == 4:
        if game.phase != "vote":
            await callback.answer("⚖️ Голосование уже завершено!", show_alert=True)
            return
        voter = game.players.get(uid)
        if not voter or not voter.alive:
            await callback.answer("❌ Голосовать могут только живые участники текущей игры!", show_alert=True)
            return

        target_id = int(parts[3])
        if target_id != 0:
            tp = game.players.get(target_id)
            if not tp or not tp.alive:
                await callback.answer("❌ Этот игрок уже выбыл.", show_alert=True)
                return

        game.day_votes[uid] = target_id
        label = "Пропуск" if target_id == 0 else game.players[target_id].full_name
        await callback.answer(f"🗳 Ваш голос: {label}")

        v_text, v_kb = _render_vote_view(game)
        try:
            await callback.message.edit_text(v_text, reply_markup=v_kb)
        except TelegramBadRequest:
            pass

        alive_count = sum(1 for p in game.players.values() if p.alive)
        if len(game.day_votes) >= alive_count:
            game.phase_event.set()
