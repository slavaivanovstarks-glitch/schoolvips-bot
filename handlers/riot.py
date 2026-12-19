"""Кооперативный ивент «Бунт на зоне!» (!бунт, !стоп бунт) с общим КД и настраиваемой наградой."""

from __future__ import annotations

import asyncio
import random
import secrets
import time
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from services.permissions import has_permission, is_chat_owner
from utils.command_filter import PrefixCommand
from utils.constants import DEFAULT_RIOT_COOLDOWN, DEFAULT_RIOT_REWARD
from utils.formatting import esc, format_coins, format_duration_ru, progress_bar, user_mention

router = Router(name="riot")

RIOT_MIN_PLAYERS = 2
RIOT_MAX_PLAYERS = 10
RIOT_LOBBY_SECONDS = 45
RIOT_ROUND_SECONDS = 25
RIOT_MAX_ROUNDS = 6
RIOT_WIN_XP = 3


@dataclass
class RiotRebel:
    user_id: int
    full_name: str
    hp: int = 100
    grenades: int = 1
    jailed: bool = False
    total_damage: int = 0
    action: str | None = None  # knife, deagle, grenade, smoke


@dataclass
class RiotGame:
    game_id: str
    chat_id: int
    creator_id: int
    reward: int
    prev_last_riot_at: int = 0
    phase: str = "lobby"  # lobby, battle, finished
    round_num: int = 0
    boss_hp: int = 350
    boss_max_hp: int = 350
    boss_stance: str = "normal"  # normal, shield, aim
    rebels: dict[int, RiotRebel] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    message_id: int = 0
    last_log: str = "🚨 Заключённые выбили двери камер — на зоне начался БУНТ!"
    round_event: asyncio.Event = field(default_factory=asyncio.Event)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None


_ACTIVE_RIOTS: dict[int, RiotGame] = {}
_RIOT_BY_ID: dict[str, RiotGame] = {}


def calc_riot_boss_hp(player_count: int) -> int:
    """Масштабируемый запас HP Босса-Саймона (чтобы бунт был настоящим испытанием!)."""
    return 160 + 95 * max(1, player_count)


def _stance_banner(stance: str) -> str:
    if stance == "shield":
        return "🛡 <b>Саймон поднял БРОНЕЩИТ!</b> (Нож/Дигл −55% урона — ломайте 💣 Гранатой!)"
    if stance == "aim":
        return "🎯 <b>Саймон ПРИЦЕЛИЛСЯ из AWP!</b> (Огромный урон — кидайте 💨 Дымовуху!)"
    return "⚡ <b>Саймон открылся для атаки!</b> (Бейте изо всех сил!)"


def _cleanup_riot(game: RiotGame) -> None:
    game.phase = "finished"
    game.round_event.set()
    if game.task and not game.task.done():
        game.task.cancel()
    if _ACTIVE_RIOTS.get(game.chat_id) is game:
        _ACTIVE_RIOTS.pop(game.chat_id, None)
    _RIOT_BY_ID.pop(game.game_id, None)


async def _get_riot_cooldown_remaining(db: Database, chat_id: int) -> int:
    """Общий КД на всю беседу для !бунт (если один игрок запустил — КД для всех)."""
    chat = await db.ensure_chat(chat_id)
    cd_sec = max(0, int(chat.get("riot_cooldown", DEFAULT_RIOT_COOLDOWN)))
    if cd_sec <= 0:
        return 0
    last_ts = int(chat.get("last_riot_at", 0))
    if last_ts <= 0:
        return 0
    return max(0, cd_sec - (int(time.time()) - last_ts))


def _alive_rebels(game: RiotGame) -> list[RiotRebel]:
    return [game.rebels[uid] for uid in game.order if game.rebels[uid].hp > 0]


def _ready_rebels(game: RiotGame) -> list[RiotRebel]:
    return [r for r in _alive_rebels(game) if not r.jailed]


def _render_lobby_text(game: RiotGame) -> str:
    plist = "\n".join(
        f"{i}. {user_mention(uid, game.rebels[uid].full_name)}"
        for i, uid in enumerate(game.order, start=1)
    )
    reward_str = f"<b>{format_coins(game.reward)}</b> + <b>+{RIOT_WIN_XP} XP</b> каждому участнику" if game.reward > 0 else f"<b>+{RIOT_WIN_XP} XP</b> и слава бунтарей"
    return (
        f"🚨 <b>БУНТ НА ЗОНЕ! — Набор бунтарей</b>\n\n"
        f"👮 Босс: <b>Начальник охраны Саймон</b> (успеть за {RIOT_MAX_ROUNDS} раундов до приезда ОМОНа!)\n"
        f"🏆 Награда за победу: {reward_str}\n\n"
        f"👥 Бунтари (<b>{len(game.order)}/{RIOT_MAX_PLAYERS}</b>, мин. {RIOT_MIN_PLAYERS}):\n"
        f"{plist}\n\n"
        f"💡 <b>Тактика победы:</b>\n"
        f"• Следите за стойкой Саймона! 🛡 Щит ломается 💣 Гранатой, от 🎯 Прицела спасает 💨 Дымовуха.\n"
        f"• Без командной игры охрана подавит бунт!\n"
        f"⏳ Старт через {RIOT_LOBBY_SECONDS} сек. (или ведущий может нажать «Начать»)."
    )


def _build_lobby_keyboard(game: RiotGame) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"🚨 Вступить в бунт ({len(game.order)}/{RIOT_MAX_PLAYERS})", callback_data=f"rt:join:{game.game_id}")],
            [
                InlineKeyboardButton(text="▶️ Начать бунт", callback_data=f"rt:start:{game.game_id}"),
                InlineKeyboardButton(text="❌ Отмена", callback_data=f"rt:cancel:{game.game_id}"),
            ],
        ]
    )


def _render_battle_text(game: RiotGame, finished_footer: str | None = None) -> str:
    boss_bar = progress_bar(game.boss_hp, game.boss_max_hp, 12)
    lines = [
        f"🚨 <b>БУНТ НА ЗОНЕ — Раунд {game.round_num}/{RIOT_MAX_ROUNDS}</b>\n",
        f"👮 <b>Начальник охраны Саймон</b>",
        f"❤️ <code>[{boss_bar}]</code> <b>{game.boss_hp}/{game.boss_max_hp} HP</b>",
    ]
    if finished_footer is None:
        lines.append(_stance_banner(game.boss_stance))

    lines.append("\n👥 <b>Отряд бунтарей:</b>")
    for uid in game.order:
        r = game.rebels[uid]
        if r.hp <= 0:
            lines.append(f"💀 <s>{esc(r.full_name)}</s> (вырублен • урон: {r.total_damage})")
        elif r.jailed and finished_footer is None:
            lines.append(f"🔒 {esc(r.full_name)} — {r.hp} HP <i>(в карцере на 1 раунд)</i>")
        else:
            mark = " ✅" if (r.action and finished_footer is None) else ""
            gr = " 💣" if r.grenades > 0 else ""
            lines.append(f"❤️ <b>{esc(r.full_name)}</b> — {r.hp} HP{gr} (урон: {r.total_damage}){mark}")

    lines.append(f"\n📜 <i>{game.last_log}</i>")
    if finished_footer is not None:
        lines.append(f"\n{finished_footer}")
    else:
        lines.append(f"\n⏳ Выберите действие за <b>{RIOT_ROUND_SECONDS} сек.</b>!")
    return "\n".join(lines)


def _build_battle_keyboard(game: RiotGame) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔪 Заточка (90%)", callback_data=f"rt:act:{game.game_id}:knife"),
                InlineKeyboardButton(text="🔫 Дигл (60% риск)", callback_data=f"rt:act:{game.game_id}:deagle"),
            ],
            [
                InlineKeyboardButton(text="💣 Граната (1/бой, против 🛡)", callback_data=f"rt:act:{game.game_id}:grenade"),
                InlineKeyboardButton(text="💨 Дым + Медпак (против 🎯)", callback_data=f"rt:act:{game.game_id}:smoke"),
            ],
        ]
    )


def resolve_riot_round(game: RiotGame) -> list[str]:
    """
    Рассчитать итог одного раунда Бунта (чистая логика боя — удобно тестировать!).
    Возвращает список строк боевого лога.
    """
    logs: list[str] = []
    smoke_active = False
    shield_broken = False
    total_round_dmg = 0

    for uid in game.order:
        r = game.rebels[uid]
        if r.hp <= 0:
            continue
        if r.jailed:
            r.jailed = False
            logs.append(f"🔓 {esc(r.full_name)} выбрался из карцера и готов к следующему раунду.")
            continue

        act = r.action or "none"
        r.action = None

        if act == "none":
            logs.append(f"😴 {esc(r.full_name)} замешкался и пропустил ход!")
            continue

        if act == "smoke":
            smoke_active = True
            injured = sorted(_alive_rebels(game), key=lambda x: x.hp)
            target_heal = injured[0] if injured else r
            healed = min(100 - target_heal.hp, 30)
            target_heal.hp += healed
            if healed > 0:
                logs.append(f"💨 {esc(r.full_name)} кинул дымовуху и подлечил {esc(target_heal.full_name)} (+{healed} HP)!")
            else:
                logs.append(f"💨 {esc(r.full_name)} накрыл отряд дымовой завесой (−50% урона Саймона)!")
            continue

        if act == "grenade":
            if r.grenades <= 0:
                act = "knife"  # fallback если гранат не осталось
            else:
                r.grenades -= 1
                dmg = random.randint(50, 75)
                if game.boss_stance == "shield":
                    dmg = int(round(dmg * 1.5))
                    shield_broken = True
                    logs.append(f"💣 {esc(r.full_name)} РАЗНЁС ЩИТ гранатой: <b>−{dmg} HP</b>!")
                else:
                    logs.append(f"💣 {esc(r.full_name)} взорвал гранату под Саймоном: <b>−{dmg} HP</b>!")
                total_round_dmg += dmg
                r.total_damage += dmg
                continue

        if act == "knife":
            if random.random() < 0.90:
                dmg = random.randint(22, 34)
                if game.boss_stance == "shield" and not shield_broken:
                    dmg = max(8, int(round(dmg * 0.45)))
                total_round_dmg += dmg
                r.total_damage += dmg
                logs.append(f"🔪 {esc(r.full_name)} ударил заточкой: −{dmg} HP.")
            else:
                logs.append(f"💨 {esc(r.full_name)} промахнулся заточкой!")
            continue

        if act == "deagle":
            if random.random() < 0.60:
                dmg = random.randint(45, 70)
                if game.boss_stance == "shield" and not shield_broken:
                    dmg = max(14, int(round(dmg * 0.45)))
                total_round_dmg += dmg
                r.total_damage += dmg
                logs.append(f"🔫 {esc(r.full_name)} попал из Дигла: <b>−{dmg} HP</b>!")
            else:
                logs.append(f"💨 {esc(r.full_name)} пальнул из Дигла мимо!")

    game.boss_hp = max(0, game.boss_hp - total_round_dmg)
    if game.boss_hp <= 0:
        return logs

    # Контратака Босса-Саймона!
    alive = _alive_rebels(game)
    if alive:
        targets_count = min(len(alive), 2 if len(alive) >= 3 else 1)
        chosen = random.sample(alive, k=targets_count)
        for victim in chosen:
            boss_dmg = random.randint(26, 44)
            if game.boss_stance == "aim":
                boss_dmg = int(round(boss_dmg * 1.7))
            if smoke_active:
                boss_dmg = max(10, int(round(boss_dmg * 0.5)))
            victim.hp = max(0, victim.hp - boss_dmg)
            if victim.hp <= 0:
                logs.append(f"💥 Саймон вырубил {esc(victim.full_name)} (−{boss_dmg} HP)!")
            else:
                logs.append(f"👮 Саймон попал по {esc(victim.full_name)}: −{boss_dmg} HP.")

        # 25% шанс кинуть одного живого бунтаря в карцер на 1 раунд
        still_alive = _alive_rebels(game)
        if len(still_alive) >= 2 and random.random() < 0.25:
            jailed_target = random.choice(still_alive)
            jailed_target.jailed = True
            logs.append(f"🔒 Саймон закрыл {esc(jailed_target.full_name)} в карцере на 1 раунд!")

    return logs


async def _run_riot_loop(bot: Bot, db: Database, game: RiotGame) -> None:
    try:
        # Фаза 1: набор игроков (45 сек или ранний старт)
        game.round_event.clear()
        try:
            await asyncio.wait_for(game.round_event.wait(), timeout=RIOT_LOBBY_SECONDS)
        except asyncio.TimeoutError:
            pass

        async with game.lock:
            if game.phase == "finished":
                return
            if len(game.order) < RIOT_MIN_PLAYERS:
                # Не набралось участников -> отменяем и возвращаем прежний last_riot_at
                await db.update_chat_fields(game.chat_id, last_riot_at=game.prev_last_riot_at)
                _cleanup_riot(game)
                try:
                    await bot.edit_message_text(
                        chat_id=game.chat_id,
                        message_id=game.message_id,
                        text="🚫 <b>Бунт отменён:</b> слишком мало смельчаков (нужно минимум 2 игрока).",
                    )
                except TelegramAPIError:
                    pass
                return

            game.phase = "battle"
            game.boss_max_hp = calc_riot_boss_hp(len(game.order))
            game.boss_hp = game.boss_max_hp
            # Обновляем общее КД для всей беседы при реальном старте боя
            await db.update_chat_fields(game.chat_id, last_riot_at=int(time.time()))

        # Фаза 2: раунды боя (до RIOT_MAX_ROUNDS)
        for rnd in range(1, RIOT_MAX_ROUNDS + 1):
            async with game.lock:
                if game.phase != "battle":
                    return
                game.round_num = rnd
                if rnd == 1:
                    game.boss_stance = "normal"
                else:
                    game.boss_stance = random.choices(
                        ["normal", "shield", "aim"], weights=[35, 35, 30], k=1
                    )[0]
                for r in game.rebels.values():
                    r.action = None
                game.round_event.clear()
                try:
                    await bot.edit_message_text(
                        chat_id=game.chat_id,
                        message_id=game.message_id,
                        text=_render_battle_text(game),
                        reply_markup=_build_battle_keyboard(game),
                    )
                except TelegramAPIError:
                    pass

            try:
                await asyncio.wait_for(game.round_event.wait(), timeout=RIOT_ROUND_SECONDS)
            except asyncio.TimeoutError:
                pass

            async with game.lock:
                if game.phase != "battle":
                    return
                round_logs = resolve_riot_round(game)
                game.last_log = "\n".join(round_logs[-6:]) if round_logs else "Тишина в блоке..."

                # Проверка победы бунтарей
                if game.boss_hp <= 0:
                    _cleanup_riot(game)
                    await db.update_chat_fields(game.chat_id, last_riot_at=int(time.time()))
                    mvp = max(game.rebels.values(), key=lambda x: x.total_damage)
                    for uid in game.order:
                        if game.reward > 0:
                            await db.add_balance(game.chat_id, uid, game.reward)
                        await db.add_xp(game.chat_id, uid, RIOT_WIN_XP)
                    reward_text = (
                        f"💰 Каждый участник получил <b>+{format_coins(game.reward)}</b> и <b>+{RIOT_WIN_XP} XP</b>!"
                        if game.reward > 0
                        else f"✨ Каждый участник получил <b>+{RIOT_WIN_XP} XP</b>!"
                    )
                    footer = (
                        f"🎉🚨 <b>БУНТ УДАЛСЯ! Начальник охраны Саймон повержен!</b>\n"
                        f"🏆 <b>MVP Бунта:</b> {user_mention(mvp.user_id, mvp.full_name)} (<b>{mvp.total_damage} урона</b>)\n"
                        f"{reward_text}"
                    )
                    try:
                        await bot.edit_message_text(
                            chat_id=game.chat_id,
                            message_id=game.message_id,
                            text=_render_battle_text(game, finished_footer=footer),
                            reply_markup=None,
                        )
                    except TelegramAPIError:
                        pass
                    return

                # Проверка поражения (все вырублены)
                if not _alive_rebels(game):
                    _cleanup_riot(game)
                    await db.update_chat_fields(game.chat_id, last_riot_at=int(time.time()))
                    footer = (
                        "🚔 <b>БУНТ ПОДАВЛЕН!</b> Все бунтари отправлены в карцер.\n"
                        f"У Саймона осталось <b>{game.boss_hp}/{game.boss_max_hp} HP</b>. Попробуйте слаженнее в следующий раз!"
                    )
                    try:
                        await bot.edit_message_text(
                            chat_id=game.chat_id,
                            message_id=game.message_id,
                            text=_render_battle_text(game, finished_footer=footer),
                            reply_markup=None,
                        )
                    except TelegramAPIError:
                        pass
                    return

        # 6 раундов закончились, босс выжил -> Подкрепление ОМОНа
        async with game.lock:
            if game.phase != "battle":
                return
            _cleanup_riot(game)
            await db.update_chat_fields(game.chat_id, last_riot_at=int(time.time()))
            footer = (
                f"🚔 <b>ВРЕМЯ ВЫШЛО! Прибыло подкрепление ОМОНа — БУНТ ПОДАВЛЕН!</b>\n"
                f"У Саймона осталось <b>{game.boss_hp}/{game.boss_max_hp} HP</b>. Награда не выдана."
            )
            try:
                await bot.edit_message_text(
                    chat_id=game.chat_id,
                    message_id=game.message_id,
                    text=_render_battle_text(game, finished_footer=footer),
                    reply_markup=None,
                )
            except TelegramAPIError:
                pass
    except asyncio.CancelledError:
        pass


# ==============================================================================
# Команды !бунт и !стоп бунт
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("стоп бунт", "остановить бунт"),
)
async def cmd_stop_riot(message: Message, bot: Bot, db: Database, config: Config) -> None:
    if not message.from_user:
        return
    game = _ACTIVE_RIOTS.get(message.chat.id)
    if not game:
        await message.reply("ℹ️ Сейчас в беседе нет активного бунта.")
        return
    allowed = (
        message.from_user.id == game.creator_id
        or await is_chat_owner(bot, db, config, message.chat.id, message.from_user.id)
        or await has_permission(bot, db, config, message.chat.id, message.from_user.id, "can_mute")
    )
    if not allowed:
        await message.reply("❌ Остановить бунт может его инициатор, модератор или владелец.")
        return

    _cleanup_riot(game)
    try:
        await bot.edit_message_reply_markup(
            chat_id=game.chat_id, message_id=game.message_id, reply_markup=None
        )
    except TelegramAPIError:
        pass
    await message.reply("🛑 Ивент «Бунт на зоне!» остановлен.")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("бунт на зоне", "бунт", "riot"),
)
async def cmd_start_riot(message: Message, bot: Bot, db: Database) -> None:
    """Запустить кооперативный ивент «Бунт на зоне!» (!бунт)."""
    if not message.from_user:
        return
    chat = await db.ensure_chat(message.chat.id)
    if not chat["fun_enabled"]:
        await message.reply("ℹ️ Раздел веселья временно отключён владельцем беседы.")
        return

    if message.chat.id in _ACTIVE_RIOTS:
        await message.reply("🚨 Бунт уже идёт в беседе! Присоединяйтесь выше (или <code>!стоп бунт</code>).")
        return

    rem = await _get_riot_cooldown_remaining(db, message.chat.id)
    if rem > 0:
        await message.reply(
            f"⏳ Охрана начеку! Общий КД на «Бунт на зоне» для всей беседы — следующий бунт через "
            f"<b>{format_duration_ru(rem)}</b>."
        )
        return

    prev_ts = int(chat.get("last_riot_at", 0))
    reward = max(0, int(chat.get("riot_reward", DEFAULT_RIOT_REWARD)))
    # Сразу фиксируем общее КД, чтобы никто параллельно не смог обойти его
    await db.update_chat_fields(message.chat.id, last_riot_at=int(time.time()))

    gid = secrets.token_hex(4)
    rebel = RiotRebel(message.from_user.id, message.from_user.full_name)
    game = RiotGame(
        game_id=gid,
        chat_id=message.chat.id,
        creator_id=message.from_user.id,
        reward=reward,
        prev_last_riot_at=prev_ts,
        rebels={rebel.user_id: rebel},
        order=[rebel.user_id],
    )
    sent = await message.reply(_render_lobby_text(game), reply_markup=_build_lobby_keyboard(game))
    game.message_id = sent.message_id
    _ACTIVE_RIOTS[message.chat.id] = game
    _RIOT_BY_ID[gid] = game
    game.task = asyncio.create_task(_run_riot_loop(bot, db, game), name=f"riot_{gid}")


@router.callback_query(F.data.startswith("rt:"))
async def cb_riot(callback: CallbackQuery, bot: Bot, db: Database, config: Config) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        return
    action, gid = parts[1], parts[2]
    uid = callback.from_user.id

    game = _RIOT_BY_ID.get(gid)
    if not game or game.phase == "finished":
        await callback.answer("🚨 Этот бунт уже завершён.", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    async with game.lock:
        if game.phase == "finished":
            await callback.answer("Бунт завершён.")
            return

        if action == "join":
            if game.phase != "lobby":
                await callback.answer("Бунт уже идёт!", show_alert=True)
                return
            if uid in game.rebels:
                await callback.answer("Вы уже в отряде бунтарей!", show_alert=True)
                return
            if len(game.order) >= RIOT_MAX_PLAYERS:
                await callback.answer("Отряд бунтарей полон!", show_alert=True)
                return
            game.rebels[uid] = RiotRebel(uid, callback.from_user.full_name)
            game.order.append(uid)
            try:
                await callback.message.edit_text(_render_lobby_text(game), reply_markup=_build_lobby_keyboard(game))
            except TelegramBadRequest:
                pass
            if len(game.order) >= RIOT_MAX_PLAYERS:
                game.round_event.set()
            await callback.answer("🚨 Вы вступили в бунт!")
            return

        if action == "start":
            if game.phase != "lobby":
                await callback.answer("Бунт уже идёт!")
                return
            is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
            if uid != game.creator_id and not is_owner:
                await callback.answer("❌ Досрочно начать может только инициатор бунта.", show_alert=True)
                return
            if len(game.order) < RIOT_MIN_PLAYERS:
                await callback.answer(f"Нужно минимум {RIOT_MIN_PLAYERS} бунтаря!", show_alert=True)
                return
            game.round_event.set()
            await callback.answer("🚨 Бунт начинается!")
            return

        if action == "cancel":
            if game.phase != "lobby":
                await callback.answer("Бунт уже идёт!")
                return
            is_owner = await is_chat_owner(bot, db, config, game.chat_id, uid)
            if uid != game.creator_id and not is_owner:
                await callback.answer("❌ Отменить может только инициатор или владелец.", show_alert=True)
                return
            await db.update_chat_fields(game.chat_id, last_riot_at=game.prev_last_riot_at)
            _cleanup_riot(game)
            try:
                await callback.message.edit_text("🚫 Набор на «Бунт на зоне» отменён.")
            except TelegramBadRequest:
                pass
            await callback.answer("Отменено.")
            return

        if action == "act" and len(parts) == 4:
            if game.phase != "battle":
                await callback.answer()
                return
            rebel = game.rebels.get(uid)
            if not rebel:
                await callback.answer("❌ Вы не участвуете в этом бунте!", show_alert=True)
                return
            if rebel.hp <= 0:
                await callback.answer("💀 Вы вырублены и не можете атаковать!", show_alert=True)
                return
            if rebel.jailed:
                await callback.answer("🔒 Вы в карцере — пропускаете этот раунд!", show_alert=True)
                return
            if rebel.action is not None:
                await callback.answer("✅ Вы уже выбрали действие в этом раунде!", show_alert=True)
                return

            move = parts[3]
            if move == "grenade" and rebel.grenades <= 0:
                await callback.answer("❌ У вас больше нет гранат! Выберите другое действие.", show_alert=True)
                return
            if move not in ("knife", "deagle", "grenade", "smoke"):
                await callback.answer()
                return

            rebel.action = move
            labels = {
                "knife": "🔪 Заточка",
                "deagle": "🔫 Дигл",
                "grenade": "💣 Граната",
                "smoke": "💨 Дымовуха + Медпак",
            }
            # Если все готовые бунтари сделали выбор -> завершаем раунд досрочно!
            if all(r.action is not None for r in _ready_rebels(game)):
                game.round_event.set()
            else:
                try:
                    await callback.message.edit_text(
                        _render_battle_text(game),
                        reply_markup=_build_battle_keyboard(game),
                    )
                except TelegramBadRequest:
                    pass
            await callback.answer(f"Выбрано: {labels[move]} ✅")
