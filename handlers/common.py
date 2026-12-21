"""Общие команды: /start, !помощь, !профиль, !топ, !правила, !заметки, репутация."""

from __future__ import annotations

import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database.db import Database
from handlers.birthdays import format_birthday_date
from services.permissions import get_effective_rank, has_permission
from services.target_resolver import resolve_target_user
from services.weather import fetch_weather
from utils.command_filter import PrefixCommand
from utils.constants import (
    ACHIEVEMENTS,
    BOT_DISPLAY_NAME,
    BUSINESS_CATALOG,
    CASE_SKINS_BY_ID,
    CLAN_ROLES,
    DEFAULT_RULES_TEXT,
    GIFT_CATALOG,
    MAIN_SERVER_NAME,
    PET_CATALOG,
    REP_COOLDOWN_SECONDS,
    SKIN_RARITIES,
    get_marriage_tier,
)
from utils.formatting import (
    calculate_level,
    esc,
    format_coins,
    format_date,
    format_duration_ru,
    progress_bar,
    user_mention,
)

router = Router(name="common")

# ==============================================================================
# Интерактивная справка (!помощь)
# ==============================================================================
_HELP_SECTIONS: dict[str, tuple[str, str]] = {
    "general": (
        "📌 Общее и профиль",
        "• <code>!помощь</code> — это меню команд\n"
        "• <code>!приветствие</code> — показать приветствие беседы\n"
        "• <code>!правила</code> — правила беседы SchoolVips\n"
        "• <code>!профиль</code> / <code>!кто я</code> — ваша карточка участника\n"
        "• <code>!ачивки</code> — система достижений и наград SV / XP\n"
        "• <code>+цитата</code> (ответом) / <code>!цитата</code> / <code>!цитаты</code> / <code>!-цитата ID</code> — цитатник беседы\n"
        "• <code>!др ДД.ММ</code> (одноразово) / <code>!ближайшие др</code> — календарь дней рождения\n"
        "• <code>!признание &lt;текст&gt;</code> (в ЛС боту) — анонимное признание в беседу\n"
        "• <code>+ник &lt;никнейм&gt;</code> / <code>-ник</code> — установить / удалить свой ник\n"
        "• <code>!ник</code> (ответом, <code>@user</code> или <code>ID</code>) • <code>!ники</code> — список ников\n"
        "• <code>!погода &lt;город&gt;</code> — текущая погода в городе\n"
        "• <code>!топ</code> — рейтинги (опыт, богачи, актив, репутация, КНБ)\n"
        "• <code>!заметки</code> — список сохранённых заметок (вызов через <code>!имя</code>)\n"
        "• Ответ <code>+</code> или <code>спасибо</code> на сообщение — выдать +1 репутацию\n"
        "• <code>!кто админ</code> — состав администрации беседы",
    ),
    "mod": (
        "🛡 Админские команды и модерация",
        "• <code>!кик [причина]</code> — исключить участника из беседы\n"
        "• <code>!бан [срок | навсегда] [причина]</code> — заблокировать на время или навсегда\n"
        "  <i>Примеры: <code>!бан 1д оск</code>, <code>!бан навсегда реклама</code></i>\n"
        "• <code>!разбан</code> — снять бан • <code>!банлист</code> — список банов\n"
        "• <code>!мут &lt;срок&gt; [причина]</code> — запретить писать на срок (от 1м до 30д; <b>навсегда нельзя!</b>)\n"
        "• <code>!размут</code> — снять мут • <code>!мутлист</code> — список мутов\n"
        "• <code>!удалить</code> (ответом) — удалить сообщение для всех\n"
        "• <code>!пред [причина]</code> / <code>!снять пред</code> / <code>!преды</code> — предупреждения\n"
        "• <code>!история</code> — история нарушений участника\n"
        "• <code>!закрепить</code> / <code>!открепить</code> — работа с закрепом\n"
        "• <code>!чат закрыть</code> / <code>!чат открыть</code> — режим тишины\n"
        "• <code>!общий сбор [текст]</code> — уведомить всех участников беседы (право задаётся рангу)\n"
        "• <code>!запретить цитаты [срок|навсегда]</code> / <code>!разрешить цитаты</code> — управление цитатником\n"
        "• <code>!отчёт админов [7|30]</code> — отчёт по работе администрации\n"
        "• <code>!аналитика [7|30]</code> — график активности чата по часам (МСК)\n"
        "• <code>+приветствие &lt;текст&gt;</code> / <code>-приветствие</code> — задать / удалить приветствие\n"
        "• <code>+правила &lt;текст&gt;</code> / <code>-правила</code> — задать / удалить правила",
    ),
    "ranks": (
        "🎖 Система рангов",
        "• <code>!ранги</code> — список всех рангов и их прав\n"
        "• <code>!ранг</code> — узнать свой ранг или ранг участника\n"
        "• <code>!кто админ</code> — список персонала по рангам\n"
        "• <code>!повысить [уровень]</code> / <code>!понизить</code> / <code>!снять</code> — управление рангами\n\n"
        "<b>Только для владельца беседы (ранг Создатель):</b>\n"
        "• <code>!создать ранг &lt;1-99&gt; &lt;название&gt;</code> — добавить новый ранг\n"
        "• <code>!переименовать ранг &lt;ур&gt; &lt;новое название&gt;</code> — изменить название\n"
        "• <code>!значок ранга &lt;ур&gt; &lt;смайлик&gt;</code> — задать смайлик (в т.ч. для Создателя 100!)\n"
        "• <code>!права ранга &lt;ур&gt;</code> — гибкая настройка прав кнопками\n"
        "• <code>!удалить ранг &lt;ур&gt;</code> — удалить кастомный ранг",
    ),
    "marriages": (
        "💍 Система браков",
        "• <code>!брак</code> (ответом или <code>@user</code>) — сделать предложение\n"
        "• <code>!мой брак</code> — информация о вашем браке и прогресс\n"
        "• <code>!браки</code> — список всех браков с фильтром по категориям\n"
        "• <code>!брачная ночь</code> — провести брачную ночь с супругом (+XP и SV)\n"
        "• <code>!родить [имя]</code> — родить ребёнка в браке\n"
        "• <code>!ребёнок</code> — карточка малыша (кормить, выгуливать! Без ухода он погибнет)\n"
        "• <code>!имя ребёнка &lt;имя&gt;</code> — задать/изменить имя ребёнка\n"
        "• <code>!развод</code> — расторгнуть брак\n\n"
        "<b>Категории браков SchoolVips:</b>\n"
        "• 💍 Обычный брак — до 3 месяцев\n"
        "• 💞 Крепкий брак — от 3 месяцев\n"
        "• 💛 Золотой брак — от 6 месяцев\n"
        "• 👑 Лучший брак SV — от 12 месяцев и более",
    ),
    "fun": (
        "🎮 Веселье, экономика и питомцы",
        "• <code>!кнб [ставка]</code> — Камень-Ножницы-Бумага между участниками\n"
        "• <code>!крестики [ставка]</code> — Крестики-нолики 1 на 1 (❌ против ⭕)\n"
        "• <code>!дуэль [@user] [ставка]</code> — Дуэль на диглах 1 на 1 в стиле CS 1.6\n"
        "• <code>!блэкджек &lt;ставка&gt;</code> / <code>!21 &lt;ставка&gt;</code> — Блэкджек (21 очко) против дилера\n"
        "• <code>!сапёр &lt;ставка&gt; [мин]</code> — Сапёр 4×4 на SV с растущим множителем\n"
        "• <code>!русская рулетка [ставка]</code> / <code>!рр [ставка]</code> — Русская рулетка для 2–6 игроков\n"
        "• <code>!крокодил</code> / <code>!стоп крокодил</code> — объясни загаданное случайное слово чату\n"
        "• <code>!бунт</code> / <code>!стоп бунт</code> — кооперативный ивент «Бунт на зоне!» против Саймона\n"
        "• <code>!суд</code> / <code>!стоп суд</code> — ролевая игра «Суд SchoolVips» с ролями и присяжными\n"
        "• <code>!гартик</code> / <code>!стоп гартик</code> — игра «Гартик» (рисуй тему в Paint в ЛС + анонимное голосование 1–5 ⭐)\n"
        "• <code>!кейсы</code> / <code>!кейс</code> (250 SV) / <code>!инвентарь</code> — кейсы CS 1.6 и скины\n"
        "• <code>!мафия</code> / <code>!стоп мафия</code> — полноценная Мафия с секретными ролями в ЛС и ночной тишиной\n"
        "• <code>!покер [ставка]</code> — Техасский Холдем (1 победитель забирает весь банк SV!)\n"
        "• <code>!угадайка &lt;ставка&gt; [1-10]</code> — угадай число от 1 до 10 и забери выигрыш ×1.5!\n"
        "• <code>!рулетка &lt;ставка&gt; [красное|черное|зеленое|0-36]</code> — рулетка на SV (КД 1 мин.)\n"
        "• <code>!ударить</code> / <code>!шлёпнуть</code> / <code>!подарить</code> / <code>!обнять</code> / <code>!поцеловать</code> (все: <code>!рп</code>)\n"
        "• <code>!вероятность &lt;событие&gt;</code> — какова вероятность, что...\n"
        "• <code>!кто &lt;текст&gt;</code> / <code>!выбери А или Б</code> / <code>!шар &lt;вопрос&gt;</code> / <code>!кубик</code>\n"
        "• <code>!награда</code> — ежедневная награда (<b>+5 опыта в день</b> + SV-коины)\n"
        "• <code>!ферма</code> — сбор SV-коинов раз в 4 часа • <code>!баланс</code> • <code>!передать</code>\n"
        "• <code>!клан</code> / <code>!создать клан &lt;имя&gt;</code> (2 500 SV) / <code>!топ кланов</code> — кланы, казна и иерархия\n"
        "• <code>!подарки</code> / <code>!подарить подарок</code> / <code>!мои подарки</code> — подарки в профиль <code>!кто я</code>\n"
        "• <code>!бизнесы</code> / <code>!бизнес</code> / <code>!топ бизнесов</code> — виртуальные бизнесы с прокачкой\n"
        "• <code>!питомцы</code> — магазин питомцев • <code>!купить питомца &lt;№&gt;</code>\n"
        "• <code>!питомец</code> — кормить, прокачивать, отправлять на прогулку\n"
        "• <code>!имя питомца &lt;кличка&gt;</code> • <code>!топ питомцев</code>",
    ),
    "servers": (
        "🔫 Мониторинг серверов CS 1.6",
        "• <code>!сервер</code> / <code>сервер</code> (без «!», в любом регистре) — онлайн, карта и игроки CS 1.6\n"
        "• <code>!сервер 1</code> / <code>сервер 1</code> — открыть конкретный сервер проекта\n\n"
        "<b>Только для владельца беседы:</b>\n"
        "• <code>+сервер IP:PORT [название]</code> — добавить сервер CS 1.6\n"
        "• <code>-сервер &lt;номер или IP&gt;</code> — удалить сервер",
    ),
    "owner": (
        "👑 Главная админ-панель владельца",
        "• <code>!панель</code> / <code>!админка</code> (или <code>/admin</code> в ЛС бота) — открыть интерактивную панель владельца\n\n"
        "<b>Быстрые команды владельца в чате:</b>\n"
        "• <code>!выдать опыт</code> / <code>!забрать опыт</code> / <code>!установить уровень</code>\n"
        "• <code>!выдать баланс</code> / <code>!забрать баланс</code> / <code>!установить баланс</code>\n"
        "• <code>!выдать питомца &lt;№&gt;</code> / <code>!забрать питомца</code>\n"
        "• <code>+приветствие &lt;текст&gt;</code> / <code>-приветствие</code>\n"
        "• <code>+правила &lt;текст&gt;</code> / <code>-правила</code>\n"
        "• <code>!+заметка &lt;имя&gt; &lt;текст&gt;</code> / <code>!-заметка &lt;имя&gt;</code>",
    ),
}


def _build_help_view(section: str = "general") -> tuple[str, InlineKeyboardMarkup]:
    title, body = _HELP_SECTIONS.get(section, _HELP_SECTIONS["general"])
    text = (
        f"📖 <b>{esc(BOT_DISPLAY_NAME)} — Справочник команд</b>\n"
        f"Все команды вызываются через восклицательный знак <code>!</code>\n\n"
        f"<b>{title}</b>\n{body}"
    )

    def _b(label: str, key: str) -> InlineKeyboardButton:
        mark = "• " if section == key else ""
        return InlineKeyboardButton(text=f"{mark}{label}", callback_data=f"help:{key}")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [_b("📌 Общее", "general"), _b("🛡 Модерация", "mod")],
            [_b("🎖 Ранги", "ranks"), _b("💍 Браки", "marriages")],
            [_b("🎮 Веселье и Питомцы", "fun"), _b("🔫 Серверы CS 1.6", "servers")],
            [_b("👑 Панель владельца", "owner")],
        ]
    )
    return text, kb


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot, db: Database, config: Config) -> None:
    """Приветствие бота в личных сообщениях или по /start (включая deep-link входа в Мафию)."""
    if message.chat.type != ChatType.PRIVATE:
        text, kb = _build_help_view("general")
        await message.reply(text, reply_markup=kb)
        return

    # Поддержка deep-link /start mafia_<chat_id> и /start court_<chat_id>
    if message.text and message.from_user:
        parts = message.text.strip().split(maxsplit=1)
        if len(parts) == 2 and parts[1].startswith("mafia_"):
            raw_cid = parts[1][6:]
            if raw_cid.lstrip("-").isdigit():
                from handlers.mafia import join_mafia_from_deeplink

                res = await join_mafia_from_deeplink(bot, db, int(raw_cid), message.from_user)
                await message.reply(res)
                return
        if len(parts) == 2 and parts[1].startswith("court_"):
            raw_cid = parts[1][6:]
            if raw_cid.lstrip("-").isdigit():
                from handlers.court import join_court_from_deeplink

                res = await join_court_from_deeplink(bot, db, int(raw_cid), message.from_user)
                await message.reply(res)
                return
        if len(parts) == 2 and parts[1].startswith("gartic_"):
            raw_cid = parts[1][7:]
            if raw_cid.lstrip("-").isdigit():
                from handlers.gartic import join_gartic_from_deeplink

                res = await join_gartic_from_deeplink(bot, db, int(raw_cid), message.from_user)
                await message.reply(res)
                return
        if len(parts) == 2 and parts[1] == "confess":
            await message.reply(
                "💌 <b>Анонимные признания SchoolVips</b>\n\n"
                "Отправьте прямо сюда сообщение в формате:\n"
                "<code>!признание Ваш анонимный текст</code>\n\n"
                "<i>Ваше имя в беседе скрыто (длина: 5–600 символов, КД 10 минут).</i>"
            )
            return

    me = await bot.get_me()
    add_url = f"https://t.me/{me.username}?startgroup=true" if me.username else None

    rows: list[list[InlineKeyboardButton]] = []
    if add_url:
        rows.append([InlineKeyboardButton(text="➕ Добавить бота в беседу", url=add_url)])

    if message.from_user:
        owned = await db.get_owner_chats(message.from_user.id, config.owner_ids)
        if owned:
            rows.append([
                InlineKeyboardButton(
                    text="👑 Открыть главную админ-панель",
                    callback_data=f"adm:home:{owned[0]['chat_id']}",
                )
            ])

    rows.append([InlineKeyboardButton(text="📖 Все команды бота", callback_data="help:general")])

    await message.reply(
        f"👋 Привет! Я — <b>{esc(BOT_DISPLAY_NAME)}</b>!\n\n"
        f"Фирменный чат-менеджер для официальной беседы проекта <b>SchoolVips</b> (Counter-Strike 1.6).\n"
        f"🔫 Сервер JailBreak: <code>{esc(MAIN_SERVER_NAME)}</code>\n\n"
        f"<b>Мои возможности:</b>\n"
        f"• 👋 Автоприветствия и правила беседы\n"
        f"• 🎖 Гибкая система рангов (ранг Создателя строго у владельца)\n"
        f"• 🛡 Модерация: <code>!кик</code>, <code>!бан</code>, <code>!мут</code>, <code>!удалить</code>, <code>!пред</code>\n"
        f"• 💍 Система браков со статусами до «Лучший брак SV»\n"
        f"• 🎮 КНБ, RP-действия, <code>!вероятность</code>, <code>!награда</code> (+5 XP/день), питомцы\n"
        f"• 📡 Живой онлайн серверов CS 1.6 (<code>+сервер IP</code>, <code>!сервер</code>)\n"
        f"• 👑 Главная админ-панель владельца (<code>!панель</code> / <code>/admin</code>)",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(PrefixCommand("помощь", "команды", "хелп", "help"))
@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    text, kb = _build_help_view("general")
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("help:"))
async def cb_help(callback: CallbackQuery) -> None:
    if not callback.data or not callback.message:
        return
    section = callback.data.split(":", 1)[1]
    text, kb = _build_help_view(section)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()


# ==============================================================================
# Профиль участника (!профиль / !кто я / !стата)
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("профиль", "кто я", "стата", "статистика", "проф"),
)
async def cmd_profile(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    """Подробная анкета участника в стиле Iris."""
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name

    chat = await db.ensure_chat(message.chat.id)
    m = await db.get_member_with_user(message.chat.id, uid)
    rank = await get_effective_rank(bot, db, config, message.chat.id, uid)
    marriage = await db.get_marriage(message.chat.id, uid)
    pet = await db.get_pet(message.chat.id, uid)
    clan = await db.get_user_clan(message.chat.id, uid)
    biz = await db.get_business(message.chat.id, uid)
    gifts = await db.get_user_gifts(message.chat.id, uid, limit=5)
    gifts_total = await db.count_user_gifts(message.chat.id, uid)
    best_skin_row, inv_total = await db.get_user_best_skin(message.chat.id, uid)
    ach_rows = await db.list_user_achievements(message.chat.id, uid)

    level, cur_xp, need_xp = calculate_level(int(m["xp"]))
    xp_bar = progress_bar(cur_xp, need_xp, length=10)

    if marriage:
        dur = max(0, int(time.time()) - int(marriage["married_at"]))
        tier = get_marriage_tier(dur)
        sp_id = int(marriage["user2_id"]) if int(marriage["user1_id"]) == uid else int(marriage["user1_id"])
        sp_name = marriage["user2_name"] if int(marriage["user1_id"]) == uid else marriage["user1_name"]
        marriage_line = (
            f"💍 Брак: {tier.emoji} <b>{esc(tier.title)}</b> с {user_mention(sp_id, sp_name)} "
            f"({format_duration_ru(dur, compact=True)})"
        )
        child = await db.get_child_by_marriage(int(marriage["id"]))
        if child:
            c_em = "👦" if child["gender"] == "boy" else "👧"
            marriage_line += f"\n👶 Ребёнок: {c_em} <b>{esc(child['name'])}</b> (🍼 {child['satiety']}% • 🧸 {child['happiness']}%)"
    else:
        marriage_line = "💍 Брак: <i>не состоит</i>"

    if pet:
        sp = PET_CATALOG.get(pet["species_id"])
        pet_line = f"🐾 Питомец: {sp.emoji if sp else '🐾'} <b>{esc(pet['nickname'])}</b> (ур. {pet['level']})"
    else:
        pet_line = "🐾 Питомец: <i>нет</i>"

    if clan:
        c_tag = f"[{esc(clan['tag'])}] " if clan.get("tag") else ""
        r_em, r_title, _ = CLAN_ROLES.get(clan["my_role"], ("👤", "Участник", 1))
        clan_line = f"🏴 Клан: <b>{c_tag}{esc(clan['name'])}</b> (ур. {clan['level']} • {r_em} {r_title})\n"
    else:
        clan_line = ""

    if biz:
        btype = BUSINESS_CATALOG.get(biz["biz_id"])
        b_em = btype.emoji if btype else "🏢"
        b_title = biz["custom_name"] or (btype.name if btype else biz["biz_id"])
        biz_line = f"{b_em} Бизнес: <b>{esc(b_title)}</b> (ур. {biz['level']})\n"
    else:
        biz_line = ""

    if gifts:
        g_rows = []
        for g in gifts:
            gitem = GIFT_CATALOG.get(g["gift_id"])
            g_em = gitem.emoji if gitem else "🎁"
            g_name = gitem.name if gitem else g["gift_id"]
            giver = esc(g.get("giver_name") or g.get("sender_name") or f"ID {g['sender_id']}")
            g_rows.append(f"  • {g_em} <b>{esc(g_name)}</b> — от <b>{giver}</b>")
        extra_g = f"\n  <i>...и ещё {gifts_total - len(gifts)} (все: <code>!мои подарки</code>)</i>" if gifts_total > len(gifts) else ""
        gifts_block = f"🎁 Подарки ({gifts_total}):\n" + "\n".join(g_rows) + extra_g + "\n"
    else:
        gifts_block = "🎁 Подарки: <i>нет</i>\n"

    if best_skin_row and (bsk := CASE_SKINS_BY_ID.get(best_skin_row["skin_id"])):
        bsk_em = SKIN_RARITIES.get(bsk.rarity, ("⚪", "", 1, 0.0))[0]
        inv_line = f"🎒 Инвентарь ({inv_total}): лучший скин — {bsk_em} <b>{esc(bsk.name)}</b>\n"
    else:
        inv_line = ""

    nick_line = f"🏷 Ник: <b>{esc(m['nickname'])}</b>\n" if m.get("nickname") else ""
    bday_line = (
        f"🎂 День рождения: <b>{esc(format_birthday_date(int(m['birth_day']), int(m['birth_month'])))}</b>\n"
        if m.get("birth_day") is not None and m.get("birth_month") is not None
        else ""
    )
    ach_emojis = "".join(
        ACHIEVEMENTS[r["ach_id"]].emoji for r in ach_rows if r["ach_id"] in ACHIEVEMENTS
    )
    ach_line = (
        f"🏅 Ачивки: <b>{len(ach_rows)}/{len(ACHIEVEMENTS)}</b> {ach_emojis}\n"
        if ach_rows
        else f"🏅 Ачивки: <b>0/{len(ACHIEVEMENTS)}</b> <i>(<code>!ачивки</code>)</i>\n"
    )

    await message.reply(
        f"🪪 <b>Профиль участника SchoolVips</b>\n\n"
        f"👤 Имя: {user_mention(uid, m['full_name'] or uname)} (<code>{uid}</code>)\n"
        f"{nick_line}"
        f"{bday_line}"
        f"🎖 Ранг: {esc(rank['emoji'])} <b>{esc(rank['name'])}</b>\n"
        f"{clan_line}"
        f"{biz_line}"
        f"⭐ Уровень: <b>{level}</b> • Опыт: <b>{m['xp']} XP</b>\n"
        f"<code>[{xp_bar}]</code> {cur_xp}/{need_xp} XP\n"
        f"💰 Баланс: <b>{format_coins(m['balance'])}</b>\n"
        f"❤️ Репутация: <b>{m['reputation']}</b>\n"
        f"{ach_line}"
        f"{marriage_line}\n"
        f"{pet_line}\n"
        f"{inv_line}"
        f"{gifts_block}"
        f"🎮 КНБ: побед <b>{m['rps_wins']}</b> / поражений <b>{m['rps_losses']}</b>\n"
        f"💬 Сообщений: <b>{m['messages_today']}</b> сегодня • <b>{m['messages_total']}</b> всего\n"
        f"⚠️ Предупреждения: <b>{m['warns_count']}/{chat['max_warns']}</b>\n"
        f"📅 В беседе с: <code>{format_date(int(m['joined_at']))}</code>"
    )


# ==============================================================================
# Интерактивный Топ участников (!топ)
# ==============================================================================
_TOP_META: dict[str, tuple[str, str]] = {
    "xp": ("✨ Топ по опыту и уровню", "xp"),
    "balance": ("💰 Топ богачей (SV-коины)", "balance"),
    "messages_total": ("💬 Топ активности (всего)", "messages_total"),
    "messages_today": ("🔥 Топ активности за сегодня", "messages_today"),
    "reputation": ("❤️ Топ по репутации", "reputation"),
    "rps_wins": ("🎮 Топ игроков в КНБ", "rps_wins"),
}


async def _render_top_view(db: Database, chat_id: int, metric: str = "xp") -> tuple[str, InlineKeyboardMarkup]:
    title, col = _TOP_META.get(metric, _TOP_META["xp"])
    rows_data = await db.get_top_members(chat_id, order_by=col, limit=10)
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}

    lines = [f"🏆 <b>{title}</b>\n"]
    if not rows_data:
        lines.append("<i>Пока недостаточно данных.</i>")
    else:
        for idx, row in enumerate(rows_data, start=1):
            uid = int(row["user_id"])
            name = row["full_name"] or f"ID {uid}"
            badge = medals.get(idx, f"<b>{idx}.</b>")
            if col == "xp":
                lvl = calculate_level(int(row["xp"]))[0]
                val = f"<b>{row['xp']} XP</b> (ур. {lvl})"
            elif col == "balance":
                val = f"<b>{format_coins(row['balance'])}</b>"
            elif col == "messages_today":
                val = f"<b>{row['messages_today']}</b> сообщ."
            elif col == "messages_total":
                val = f"<b>{row['messages_total']}</b> сообщ."
            elif col == "reputation":
                val = f"<b>{row['reputation']}</b> ❤️"
            else:
                val = f"<b>{row['rps_wins']}</b> побед"
            lines.append(f"{badge} {user_mention(uid, name)} — {val}")

    def _b(label: str, key: str) -> InlineKeyboardButton:
        mark = "• " if metric == key else ""
        return InlineKeyboardButton(text=f"{mark}{label}", callback_data=f"top:{chat_id}:{key}")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [_b("✨ Опыт", "xp"), _b("💰 Баланс", "balance")],
            [_b("💬 Актив", "messages_total"), _b("🔥 Сегодня", "messages_today")],
            [_b("❤️ Репутация", "reputation"), _b("🎮 КНБ", "rps_wins")],
        ]
    )
    return "\n".join(lines), kb


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("топ опыта", "топ богатых", "топ актива", "топ реп", "топ"),
)
async def cmd_top(message: Message, cmd_matched: str, db: Database) -> None:
    metric_map = {
        "топ опыта": "xp",
        "топ богатых": "balance",
        "топ актива": "messages_total",
        "топ реп": "reputation",
        "топ": "xp",
    }
    metric = metric_map.get(cmd_matched, "xp")
    text, kb = await _render_top_view(db, message.chat.id, metric)
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("top:"))
async def cb_top(callback: CallbackQuery, db: Database) -> None:
    if not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    chat_id, metric = int(parts[1]), parts[2]
    text, kb = await _render_top_view(db, chat_id, metric)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()


# ==============================================================================
# Правила беседы (!правила, +правила, -правила)
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "установить правила",
        "задать правила",
        exact_prefix_forms=("+правила", "!+правила"),
    ),
)
async def cmd_set_rules(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_set_rules"
    ):
        await message.reply("❌ У вас недостаточно прав для изменения правил.")
        return

    new_text = cmd_args.strip()
    if not new_text and message.reply_to_message:
        new_text = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
    if not new_text:
        await message.reply(
            "📜 Укажите текст правил после команды или ответьте на готовое сообщение.\n"
            "<b>Пример:</b> <code>+правила 1. Уважайте участников...</code>"
        )
        return

    await db.update_chat_fields(message.chat.id, rules_text=new_text[:3500])
    await message.reply("✅ Правила беседы обновлены! Посмотреть: <code>!правила</code>.")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "удалить правила",
        exact_prefix_forms=("-правила", "!-правила"),
    ),
)
async def cmd_delete_rules(
    message: Message, bot: Bot, db: Database, config: Config
) -> None:
    """Удалить текущие правила беседы (-правила)."""
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_set_rules"
    ):
        await message.reply("❌ У вас недостаточно прав для удаления правил.")
        return

    await db.update_chat_fields(message.chat.id, rules_text="")
    await message.reply(
        "🗑 Текущие правила беседы <b>удалены</b>.\n"
        "Задать новые: <code>+правила &lt;текст&gt;</code> • Вернуть стандарт: <code>!правила сброс</code>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("правила", "rules"),
)
async def cmd_rules(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    sub = cmd_args.strip().lower()
    if sub in ("сброс", "reset", "стандарт"):
        if not message.from_user or not await has_permission(
            bot, db, config, message.chat.id, message.from_user.id, "can_set_rules"
        ):
            await message.reply("❌ У вас недостаточно прав для сброса правил.")
            return
        await db.update_chat_fields(message.chat.id, rules_text=None)
        await message.reply("🔄 Правила сброшены к стандартному шаблону <b>SchoolVips</b>.")
        return

    chat = await db.ensure_chat(message.chat.id)
    raw_rules = chat["rules_text"]
    if raw_rules == "":
        await message.reply(
            "ℹ️ Правила в беседе сейчас не установлены (удалены).\n"
            "Установить новые: <code>+правила &lt;текст&gt;</code> • "
            "Вернуть стандартные: <code>!правила сброс</code>"
        )
        return

    rules = DEFAULT_RULES_TEXT if raw_rules is None else raw_rules
    try:
        await message.reply(rules, disable_web_page_preview=True)
    except TelegramBadRequest:
        await message.reply(esc(rules), disable_web_page_preview=True)


# ==============================================================================
# Репутация (ответ "+", "спасибо", "!+реп", "!реп")
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("реп", "репутация"),
)
async def cmd_rep_info(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    if not message.from_user:
        return
    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name
    member = await db.ensure_member(message.chat.id, uid)
    await message.reply(
        f"❤️ Репутация {user_mention(uid, uname)}: <b>{member['reputation']}</b>\n"
        f"<i>Чтобы повысить репутацию участнику, ответьте на его сообщение <code>+</code> или словом «спасибо».</i>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    F.reply_to_message,
    F.text,
    F.text.func(lambda t: t.strip().lower() in {"+", "++", "+реп", "!+реп", "спасибо", "спс", "благодарю"}),
)
async def cmd_give_reputation(message: Message, db: Database) -> None:
    """Повысить репутацию участнику в ответ на его сообщение (как в Iris)."""
    if not message.from_user or not message.reply_to_message or not message.reply_to_message.from_user:
        return
    target = message.reply_to_message.from_user
    if target.is_bot or target.id == message.from_user.id:
        return

    giver = await db.ensure_member(message.chat.id, message.from_user.id)
    now = int(time.time())
    last_rep = int(giver["last_rep_given_at"])
    if last_rep > 0 and (now - last_rep) < REP_COOLDOWN_SECONDS:
        # Тихо игнорируем обычное «спасибо» на кулдауне, отвечаем только если явно написано !+реп / +реп / +
        if message.text and message.text.strip().lower() in {"+", "++", "+реп", "!+реп"}:
            rem = REP_COOLDOWN_SECONDS - (now - last_rep)
            await message.reply(
                f"⏳ Повышать репутацию можно раз в 6 часов. Осталось: <b>{format_duration_ru(rem, compact=True)}</b>."
            )
        return

    await db.upsert_user(target.id, target.username, target.first_name, target.last_name, target.full_name)
    new_rep = await db.add_reputation(message.chat.id, target.id, message.from_user.id, delta=1, now_ts=now)
    await message.reply(
        f"❤️ {user_mention(message.from_user.id, message.from_user.full_name)} повысил(а) репутацию "
        f"{user_mention(target.id, target.full_name)}! Теперь у него(неё) <b>{new_rep} ❤️</b>."
    )


# ==============================================================================
# Заметки / Триггеры беседы (как в Iris: !+заметка вип ..., !вип)
# ==============================================================================
@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("заметки", "список заметок"),
)
async def cmd_notes_list(message: Message, db: Database) -> None:
    notes = await db.list_notes(message.chat.id)
    if not notes:
        await message.reply(
            "📝 В беседе пока нет заметок.\n"
            "Администрация может добавить заметку: <code>!+заметка вип Описание привилегий...</code>"
        )
        return
    names = ", ".join(f"<code>!{esc(n['name'])}</code>" for n in notes)
    await message.reply(
        f"📝 <b>Заметки беседы SchoolVips ({len(notes)}):</b>\n\n{names}\n\n"
        f"<i>Напишите название заметки с <code>!</code>, чтобы открыть её текст.</i>"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("+заметка", "добавить заметку"),
)
async def cmd_add_note(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_notes"
    ):
        await message.reply("❌ У вас нет права управлять заметками беседы.")
        return

    parts = cmd_args.strip().split(maxsplit=1)
    name = parts[0].strip().lower().lstrip("!") if parts else ""
    content = parts[1].strip() if len(parts) > 1 else ""
    if not content and message.reply_to_message:
        content = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()

    if not name or not content:
        await message.reply(
            "📝 <b>Использование:</b> <code>!+заметка &lt;имя&gt; &lt;текст&gt;</code>\n"
            "<b>Пример:</b> <code>!+заметка вип Покупка VIP и хука на JB — пишите создателю!</code>"
        )
        return

    if len(name) > 30 or " " in name:
        await message.reply("❌ Имя заметки должно быть одним словом до 30 символов.")
        return

    await db.upsert_note(message.chat.id, name, content[:3500], message.from_user.id)
    await message.reply(f"✅ Заметка <code>!{esc(name)}</code> сохранена!")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("-заметка", "удалить заметку"),
)
async def cmd_delete_note(
    message: Message, cmd_args: str, bot: Bot, db: Database, config: Config
) -> None:
    if not message.from_user:
        return
    if not await has_permission(
        bot, db, config, message.chat.id, message.from_user.id, "can_notes"
    ):
        await message.reply("❌ У вас нет права удалять заметки.")
        return

    name = cmd_args.strip().lower().lstrip("!")
    if not name:
        await message.reply("📝 Укажите имя заметки: <code>!-заметка вип</code>")
        return

    ok = await db.delete_note(message.chat.id, name)
    if not ok:
        await message.reply(f"❌ Заметка <code>!{esc(name)}</code> не найдена.")
        return
    await message.reply(f"🗑 Заметка <code>!{esc(name)}</code> удалена.")


# ==============================================================================
# Система ников (+ник, -ник, !ник, !ники) и погода (!погода)
# ==============================================================================
NICKS_PER_PAGE = 15


def _build_nicks_list_view(
    nicks: list[dict], chat_id: int, page: int = 0
) -> tuple[str, InlineKeyboardMarkup | None]:
    total = len(nicks)
    if total == 0:
        return (
            "🏷 В беседе пока никто не установил себе ник.\n"
            "Установить свой ник: <code>+ник ВашНик</code>"
        ), None

    total_pages = max(1, (total + NICKS_PER_PAGE - 1) // NICKS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    chunk = nicks[page * NICKS_PER_PAGE : (page + 1) * NICKS_PER_PAGE]

    lines = [f"🏷 <b>Список ников участников ({total}):</b>\n"]
    start_num = page * NICKS_PER_PAGE + 1
    for idx, row in enumerate(chunk, start=start_num):
        uid = int(row["user_id"])
        uname = row["full_name"] or f"ID {uid}"
        lines.append(f"{idx}. <b>{esc(row['nickname'])}</b> — {esc(uname)}")

    if total_pages <= 1:
        return "\n".join(lines), None

    lines.append(f"\n<i>Страница {page + 1} из {total_pages}</i>")
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"nicks:{chat_id}:{page - 1}"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"nicks:{chat_id}:{page + 1}"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=[nav])


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "установить ник",
        exact_prefix_forms=("+ник", "!+ник"),
    ),
)
async def cmd_set_nickname(message: Message, cmd_args: str, db: Database) -> None:
    """Установить свой ник в беседе (+ник <название ника>)."""
    if not message.from_user:
        return

    raw_nick = cmd_args.strip().strip("\"'«»").strip()
    if not raw_nick:
        await message.reply(
            "🏷 Укажите желаемый ник после команды!\n"
            "<b>Пример:</b> <code>+ник Саймон</code>\n"
            "Удалить ник: <code>-ник</code>"
        )
        return

    if "\n" in raw_nick or "\r" in raw_nick:
        await message.reply("❌ Ник должен быть в одну строку.")
        return

    if len(raw_nick) > 32:
        await message.reply("❌ Слишком длинный ник (максимум 32 символа).")
        return

    await db.set_nickname(message.chat.id, message.from_user.id, raw_nick)
    await message.reply(
        f"✅ {user_mention(message.from_user.id, message.from_user.full_name)}, "
        f"ваш новый ник установлен: <b>{esc(raw_nick)}</b>!"
    )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand(
        "удалить ник",
        exact_prefix_forms=("-ник", "!-ник"),
    ),
)
async def cmd_delete_nickname(message: Message, db: Database) -> None:
    """Удалить свой ник (-ник)."""
    if not message.from_user:
        return
    current = await db.get_nickname(message.chat.id, message.from_user.id)
    if not current:
        await message.reply("ℹ️ У вас и так не установлен ник.")
        return
    await db.set_nickname(message.chat.id, message.from_user.id, None)
    await message.reply("🗑 Ваш ник удалён.")


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ники", "список ников"),
)
async def cmd_nicknames_list(message: Message, db: Database) -> None:
    """Показать список всех установленных ников беседы (!ники)."""
    nicks = await db.list_nicknames(message.chat.id)
    text, kb = _build_nicks_list_view(nicks, message.chat.id, page=0)
    await message.reply(text, reply_markup=kb)


@router.callback_query(F.data.startswith("nicks:"))
async def cb_nicknames_list(callback: CallbackQuery, db: Database) -> None:
    if not callback.data or not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    chat_id, page = int(parts[1]), int(parts[2])
    nicks = await db.list_nicknames(chat_id)
    text, kb = _build_nicks_list_view(nicks, chat_id, page=page)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("ник"),
)
async def cmd_get_nickname(message: Message, cmd_args: str, bot: Bot, db: Database) -> None:
    """Показать ник участника (ответом, по @username, @ID или ID) или свой собственный (!ник)."""
    if not message.from_user:
        return

    target, _ = await resolve_target_user(message, cmd_args, db, bot)
    if not target and cmd_args.strip():
        await message.reply(
            "❌ Пользователь не найден. Ответьте на его сообщение командой <code>!ник</code>, "
            "либо укажите <code>@username</code> или числовой <code>ID</code>."
        )
        return

    uid = target.user_id if target else message.from_user.id
    uname = target.full_name if target else message.from_user.full_name
    nick = await db.get_nickname(message.chat.id, uid)

    if nick:
        await message.reply(
            f"🏷 Ник пользователя {user_mention(uid, uname)}: <b>{esc(nick)}</b>"
        )
    else:
        hint = "\nУстановить ник: <code>+ник ВашНик</code>" if uid == message.from_user.id else ""
        await message.reply(
            f"ℹ️ У пользователя {user_mention(uid, uname)} пока не установлен ник.{hint}"
        )


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    PrefixCommand("погода", "weather"),
)
async def cmd_weather(message: Message, cmd_args: str) -> None:
    """!погода <название города> — текущая погода в городе с указанием страны."""
    city = cmd_args.strip().strip("\"'«»").strip()
    if not city:
        await message.reply(
            "🌤 Укажите название города!\n"
            "<b>Примеры:</b> <code>!погода Москва</code> • <code>!погода Екатеринбург</code>"
        )
        return

    wait_msg = await message.reply(f"🔍 Узнаю погоду в городе <b>{esc(city)}</b>...")
    wx, err = await fetch_weather(city)
    if err or wx is None:
        try:
            await wait_msg.edit_text(f"❌ {esc(err or 'Не удалось получить погоду.')}")
        except TelegramBadRequest:
            await message.reply(f"❌ {esc(err or 'Не удалось получить погоду.')}")
        return

    region_part = f", {esc(wx.region)}" if (wx.region and wx.region.lower() != wx.city.lower()) else ""
    temp_sign = "+" if wx.temperature > 0 else ""
    feels_sign = "+" if wx.feels_like > 0 else ""

    text = (
        f"{wx.emoji} <b>Погода: {esc(wx.city)}</b>{region_part}\n"
        f"🌍 Страна: <b>{esc(wx.country)}</b>\n\n"
        f"🌡 Температура: <b>{temp_sign}{wx.temperature:.1f}°C</b> "
        f"(ощущается как <b>{feels_sign}{wx.feels_like:.1f}°C</b>)\n"
        f"☁️ Состояние: <b>{esc(wx.description)}</b>\n"
        f"💧 Влажность: <b>{wx.humidity}%</b>\n"
        f"💨 Ветер: <b>{wx.wind_speed:.1f} м/с</b>\n"
        f"🧭 Давление: <b>{wx.pressure_mmhg} мм рт. ст.</b>"
    )
    try:
        await wait_msg.edit_text(text)
    except TelegramBadRequest:
        await message.reply(text)


@router.message(
    F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
    F.text,
    F.text.startswith("!"),
)
async def cmd_note_trigger_catchall(message: Message, db: Database) -> None:
    """Вызов пользовательской заметки через !<имя> (должен быть ПОСЛЕДНИМ обработчиком!)."""
    if not message.text:
        return
    rest = message.text.strip()[1:].strip()
    if not rest:
        return
    token = rest.split()[0].lower()
    note = await db.get_note(message.chat.id, token)
    if not note:
        return
    try:
        await message.reply(note["content"], disable_web_page_preview=True)
    except TelegramBadRequest:
        await message.reply(esc(note["content"]), disable_web_page_preview=True)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    F.text,
    F.text.func(lambda t: t.strip().startswith(("!", "+", "-"))),
)
async def cmd_private_group_only_hint(message: Message, bot: Bot) -> None:
    """Подсказка в ЛС, если пользователь ввёл групповую команду (!сервер, +сервер, !ферма и т.д.)."""
    me = await bot.get_me()
    rows: list[list[InlineKeyboardButton]] = []
    if me.username:
        rows.append([
            InlineKeyboardButton(
                text="➕ Добавить бота в беседу",
                url=f"https://t.me/{me.username}?startgroup=true",
            )
        ])
    await message.reply(
        "ℹ️ <b>Эта команда работает в беседе (группе)!</b>\n\n"
        "Все игровые профили, серверы CS 1.6, ранги, браки, питомцы и модерация "
        "привязаны к конкретной беседе проекта <b>SchoolVips</b>.\n\n"
        "👉 Добавьте меня в беседу (или тестовую группу), выдайте права администратора "
        "и напишите эту команду там!\n\n"
        "В ЛС бота доступны: <code>/start</code>, <code>!помощь</code> и <code>/admin</code> (панель владельца).",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
    )
