"""Константы проекта SchoolVips | Менеджер."""

from __future__ import annotations

from dataclasses import dataclass

BOT_DISPLAY_NAME = "SchoolVips | Менеджер"
PROJECT_NAME = "SchoolVips"
MAIN_SERVER_NAME = "[JB] ПОБЕГ ИЗ ШКОЛЫ 12+ [FREE VIP + HOOK]"

# Серверы CS 1.6, добавляемые по умолчанию в каждую беседу проекта
DEFAULT_SERVERS: tuple[dict, ...] = (
    {
        "host": "37.230.210.239",
        "port": 55555,
        "custom_name": "[JB] ПОБЕГ ИЗ ШКОЛЫ 12+ [FREE VIP + HOOK]",
    },
)

# ==============================================================================
# Система рангов
# ==============================================================================
MEMBER_RANK_LEVEL = 0
CREATOR_RANK_LEVEL = 100  # Строго закреплён за владельцем беседы!

PERMISSION_KEYS: tuple[str, ...] = (
    "can_delete",
    "can_mute",
    "can_warn",
    "can_kick",
    "can_ban",
    "can_set_welcome",
    "can_set_rules",
    "can_manage_ranks",
    "can_pin",
    "can_notes",
)

PERMISSION_LABELS: dict[str, str] = {
    "can_delete": "Удаление сообщений (!удалить)",
    "can_mute": "Мут / размут (!мут)",
    "can_warn": "Предупреждения (!пред)",
    "can_kick": "Кик участников (!кик)",
    "can_ban": "Бан / разбан (!бан)",
    "can_set_welcome": "Настройка приветствия",
    "can_set_rules": "Настройка правил",
    "can_manage_ranks": "Выдача и снятие рангов",
    "can_pin": "Закрепление сообщений",
    "can_notes": "Управление заметками",
}

DEFAULT_RANKS: list[dict] = [
    {
        "level": MEMBER_RANK_LEVEL,
        "name": "Участник",
        "emoji": "👤",
        "can_delete": 0,
        "can_mute": 0,
        "can_warn": 0,
        "can_kick": 0,
        "can_ban": 0,
        "can_set_welcome": 0,
        "can_set_rules": 0,
        "can_manage_ranks": 0,
        "can_pin": 0,
        "can_notes": 0,
    },
    {
        "level": 1,
        "name": "Мл. модератор",
        "emoji": "🛡",
        "can_delete": 1,
        "can_mute": 1,
        "can_warn": 1,
        "can_kick": 0,
        "can_ban": 0,
        "can_set_welcome": 0,
        "can_set_rules": 0,
        "can_manage_ranks": 0,
        "can_pin": 0,
        "can_notes": 0,
    },
    {
        "level": 2,
        "name": "Ст. модератор",
        "emoji": "⚔️",
        "can_delete": 1,
        "can_mute": 1,
        "can_warn": 1,
        "can_kick": 1,
        "can_ban": 0,
        "can_set_welcome": 0,
        "can_set_rules": 0,
        "can_manage_ranks": 0,
        "can_pin": 1,
        "can_notes": 1,
    },
    {
        "level": 3,
        "name": "Гл. модератор",
        "emoji": "🔥",
        "can_delete": 1,
        "can_mute": 1,
        "can_warn": 1,
        "can_kick": 1,
        "can_ban": 1,
        "can_set_welcome": 1,
        "can_set_rules": 1,
        "can_manage_ranks": 1,
        "can_pin": 1,
        "can_notes": 1,
    },
    {
        "level": 4,
        "name": "Зам. создателя",
        "emoji": "💎",
        "can_delete": 1,
        "can_mute": 1,
        "can_warn": 1,
        "can_kick": 1,
        "can_ban": 1,
        "can_set_welcome": 1,
        "can_set_rules": 1,
        "can_manage_ranks": 1,
        "can_pin": 1,
        "can_notes": 1,
    },
    {
        "level": CREATOR_RANK_LEVEL,
        "name": "Создатель",
        "emoji": "👑",
        "can_delete": 1,
        "can_mute": 1,
        "can_warn": 1,
        "can_kick": 1,
        "can_ban": 1,
        "can_set_welcome": 1,
        "can_set_rules": 1,
        "can_manage_ranks": 1,
        "can_pin": 1,
        "can_notes": 1,
    },
]

# ==============================================================================
# Ограничения модерации
# ==============================================================================
MIN_MUTE_SECONDS = 60                  # 1 минута (минимум для Telegram)
MAX_MUTE_SECONDS = 30 * 86400          # 30 дней (навсегда мут выдавать нельзя!)

# ==============================================================================
# Приветствие и правила по умолчанию
# ==============================================================================
DEFAULT_WELCOME_TEXT = (
    "👋 Добро пожаловать в официальную беседу проекта <b>SchoolVips</b>, {name}!\n\n"
    "🔫 Наши серверы Counter-Strike 1.6 ждут тебя, включая легендарный JailBreak:\n"
    "<code>[JB] ПОБЕГ ИЗ ШКОЛЫ 12+ [FREE VIP + HOOK]</code>\n\n"
    "📌 Полезные команды:\n"
    "• <code>!сервер</code> — онлайн серверов CS 1.6 и список игроков\n"
    "• <code>!правила</code> — правила нашей беседы\n"
    "• <code>!награда</code> — ежедневная награда (+5 опыта)\n"
    "• <code>!помощь</code> — все команды бота\n\n"
    "👥 Участников в беседе: <b>{count}</b>. Приятного общения!"
)

DEFAULT_RULES_TEXT = (
    "📜 <b>Правила беседы проекта SchoolVips</b>\n\n"
    "1️⃣ Уважайте участников и администрацию проекта.\n"
    "2️⃣ Запрещены оскорбления родных, разжигание конфликтов и травля.\n"
    "3️⃣ Запрещён спам, флуд, реклама сторонних серверов CS 1.6 и скам-ссылок.\n"
    "4️⃣ Запрещён шок-контент и материалы 18+.\n"
    "5️⃣ По вопросам разбана и привилегий обращайтесь к персоналу (<code>!кто админ</code>).\n\n"
    "⚠️ За нарушение правил выдаются предупреждения (<code>!пред</code>), мут или бан."
)

# ==============================================================================
# Система опыта и уровней
# ==============================================================================
XP_PER_LEVEL = 25          # Каждые 25 опыта = новый уровень (при +5 XP/день = 5 дней на уровень)
DEFAULT_DAILY_XP = 5       # Точно по ТЗ: +5 опыта в день
DEFAULT_DAILY_COINS = 50   # Бонус SV-коинов к ежедневной награде
FARM_COOLDOWN_SECONDS = 4 * 3600  # 4 часа между !ферма
REP_COOLDOWN_SECONDS = 6 * 3600   # 6 часов между выдачами репутации

# ==============================================================================
# Система браков (категории строго по ТЗ)
# ==============================================================================
@dataclass(frozen=True)
class MarriageTier:
    key: str
    title: str
    emoji: str
    min_days: int
    description: str


MARRIAGE_TIERS: tuple[MarriageTier, ...] = (
    MarriageTier(
        key="best_sv",
        title="Лучший брак SV",
        emoji="👑",
        min_days=365,
        description="от 12 месяцев и более",
    ),
    MarriageTier(
        key="golden",
        title="Золотой брак",
        emoji="💛",
        min_days=180,
        description="от 6 месяцев",
    ),
    MarriageTier(
        key="strong",
        title="Крепкий брак",
        emoji="💞",
        min_days=90,
        description="от 3 месяцев",
    ),
    MarriageTier(
        key="regular",
        title="Обычный брак",
        emoji="💍",
        min_days=0,
        description="до 3 месяцев",
    ),
)


def get_marriage_tier(duration_seconds: int) -> MarriageTier:
    """Определить категорию брака по его длительности в секундах."""
    days = max(0, duration_seconds) // 86400
    for tier in MARRIAGE_TIERS:
        if days >= tier.min_days:
            return tier
    return MARRIAGE_TIERS[-1]


def get_next_marriage_tier(duration_seconds: int) -> tuple[MarriageTier | None, int]:
    """Вернуть следующую категорию брака и сколько дней до неё осталось."""
    days = max(0, duration_seconds) // 86400
    # Идём от младшего к старшему
    ordered = list(reversed(MARRIAGE_TIERS))
    for tier in ordered:
        if days < tier.min_days:
            return tier, tier.min_days - days
    return None, 0


# ==============================================================================
# Каталог питомцев
# ==============================================================================
@dataclass(frozen=True)
class PetSpecies:
    species_id: str
    name: str
    emoji: str
    rarity: str
    price: int
    base_income: int  # Базовый бонус SV-коинов за прогулку / ферму
    description: str


PET_CATALOG: dict[str, PetSpecies] = {
    "school_cat": PetSpecies(
        species_id="school_cat",
        name="Школьный кот",
        emoji="🐱",
        rarity="Обычный",
        price=200,
        base_income=20,
        description="Ленивый кот из столовой, но приносит удачу на бунте.",
    ),
    "guard_dog": PetSpecies(
        species_id="guard_dog",
        name="Сторожевой пёс",
        emoji="🐶",
        rarity="Редкий",
        price=450,
        base_income=35,
        description="Верный пёс охраны JailBreak — чует нычки за версту.",
    ),
    "cunning_fox": PetSpecies(
        species_id="cunning_fox",
        name="Хитрый лис",
        emoji="🦊",
        rarity="Редкий",
        price=800,
        base_income=55,
        description="Мастер побегов из школы и скрытых карманов с SV-коинами.",
    ),
    "warden_eagle": PetSpecies(
        species_id="warden_eagle",
        name="Орёл-надзиратель",
        emoji="🦅",
        rarity="Эпический",
        price=1500,
        base_income=85,
        description="Зоркий орёл Саймона, контролирующий весь двор.",
    ),
    "rebel_wolf": PetSpecies(
        species_id="rebel_wolf",
        name="Волк-бунтарь",
        emoji="🐺",
        rarity="Эпический",
        price=2500,
        base_income=125,
        description="Гроза охранников, добывает щедрый лут на прогулках.",
    ),
    "sv_dragon": PetSpecies(
        species_id="sv_dragon",
        name="Дракон SchoolVips",
        emoji="🐉",
        rarity="Легендарный",
        price=5000,
        base_income=220,
        description="Легендарный талисман проекта SchoolVips с максимальным доходом!",
    ),
}

PET_FEED_COST = 25
PET_FEED_COOLDOWN = 2 * 3600       # 2 часа
PET_WALK_COOLDOWN = 3 * 3600       # 3 часа

# ==============================================================================
# Рулетка, брачная ночь и дети
# ==============================================================================
ROULETTE_COOLDOWN_SECONDS = 60     # 1 минута КД на рулетку против спама
ROULETTE_MIN_BET = 10
ROULETTE_MAX_BET = 100_000

WEDDING_NIGHT_COOLDOWN = 12 * 3600  # 12 часов между брачными ночами
CHILD_FEED_COST = 20                # Стоимость кормления ребёнка (SV)
CHILD_ACTION_COOLDOWN = 3600        # 1 час КД между кормлением / прогулкой
CHILD_DECAY_PER_HOUR = 4            # -4% сытости и -4% настроения в час (~25 часов без ухода -> гибель)

# ==============================================================================
# Роли игры «Мафия»
# ==============================================================================
@dataclass(frozen=True)
class MafiaRoleInfo:
    key: str
    name: str
    emoji: str
    team: str  # 'mafia', 'town', 'neutral'
    goal: str
    night_prompt: str


MAFIA_ROLES: dict[str, MafiaRoleInfo] = {
    "don": MafiaRoleInfo(
        key="don",
        name="Дон мафии",
        emoji="🎩",
        team="mafia",
        goal="Вы — глава мафии! Ночью выбирайте жертву (ваш голос решающий среди мафии), днём скрывайте свою роль. Победа, когда мафии не меньше, чем остальных.",
        night_prompt="🔪 Выберите жертву, которую мафия устранит этой ночью:",
    ),
    "mafia": MafiaRoleInfo(
        key="mafia",
        name="Мафия",
        emoji="🔪",
        team="mafia",
        goal="Вы — член мафии! Ночью выбирайте жертву вместе с командой, днём притворяйтесь мирным. Победа, когда мафии не меньше, чем остальных.",
        night_prompt="🔪 Выберите жертву для ночного нападения:",
    ),
    "doctor": MafiaRoleInfo(
        key="doctor",
        name="Доктор",
        emoji="💉",
        team="town",
        goal="Вы — Доктор! Каждую ночь спасайте одного игрока от смерти (нельзя лечить одного и того же дважды подряд; себя — не больше 1 раза за игру).",
        night_prompt="💉 Кого вы будете лечить этой ночью?",
    ),
    "sheriff": MafiaRoleInfo(
        key="sheriff",
        name="Комиссар",
        emoji="🕵️",
        team="town",
        goal="Вы — Комиссар! Каждую ночь проверяйте одного игрока, чтобы узнать, мирный он или преступник, и выведите мафию на чистую воду днём.",
        night_prompt="🕵️ Кого проверить этой ночью?",
    ),
    "beauty": MafiaRoleInfo(
        key="beauty",
        name="Красотка",
        emoji="💋",
        team="town",
        goal="Вы — Красотка! Ночью вы отвлекаете выбранного игрока, блокируя его ночное действие (если выберите мафию — она не сможет убить!).",
        night_prompt="💋 К кому вы заглянете этой ночью (блокировка ночного хода)?",
    ),
    "maniac": MafiaRoleInfo(
        key="maniac",
        name="Маньяк",
        emoji="🪓",
        team="neutral",
        goal="Вы — Маньяк-одиночка! Вы играете сам за себя и каждую ночь убиваете выбранную цель. Побеждаете, оставшись последним выжившим.",
        night_prompt="🪓 Выберите свою жертву на эту ночь:",
    ),
    "citizen": MafiaRoleInfo(
        key="citizen",
        name="Мирный житель",
        emoji="🧑",
        team="town",
        goal="Вы — Мирный житель! Ночью вы спите, а днём вычисляете мафию и голосуете за её изгнание на городском суде.",
        night_prompt="",
    ),
}


def pet_upgrade_cost(current_level: int, base_price: int) -> int:
    """Стоимость прокачки питомца до следующего уровня."""
    return max(75, int((base_price * 0.35) + current_level * 90))


# ==============================================================================
# RP-действия (система веселья)
# ==============================================================================
# Формат: ключ команды -> (эмодзи, шаблон действия, разрешено ли на себя)
RP_ACTIONS: dict[str, tuple[str, str, bool]] = {
    "ударить": ("🥊", "{actor} отвесил(а) мощный удар по {target}!", False),
    "шлёпнуть": ("👋", "{actor} звонко шлёпнул(а) {target}!", False),
    "шлепнуть": ("👋", "{actor} звонко шлёпнул(а) {target}!", False),
    "обнять": ("🤗", "{actor} крепко обнял(а) {target}!", False),
    "поцеловать": ("💋", "{actor} нежно поцеловал(а) {target}!", False),
    "пожать руку": ("🤝", "{actor} крепко пожал(а) руку {target}!", False),
    "куснуть": ("🦷", "{actor} неожиданно куснул(а) {target}!", False),
    "погладить": ("🥰", "{actor} ласково погладил(а) по голове {target}!", False),
    "дать пять": ("🙌", "{actor} дал(а) пять {target}!", False),
    "похвалить": ("👏", "{actor} от души похвалил(а) {target}!", False),
    "убить": ("🔫", "{actor} оформил(а) хедшот с дигла по {target} (в RP)!", False),
    "арестовать": ("🚔", "{actor} заковывает {target} в наручники и отправляет в карцер!", False),
    "подкинуть": ("🎈", "{actor} подкинул(а) {target} высоко в воздух!", False),
}

MAGIC_BALL_ANSWERS: tuple[str, ...] = (
    "🟢 Бесспорно, да!",
    "🟢 Определённо да — как бунт на JB!",
    "🟢 Все звёзды SchoolVips говорят «Да».",
    "🟢 Весьма вероятно.",
    "🟡 Пока неясно, спроси чуть позже.",
    "🟡 50 на 50 — как повезёт с Саймоном.",
    "🟡 Лучше не рассказывать сейчас.",
    "🔴 Даже не думай об этом.",
    "🔴 Мой ответ — нет.",
    "🔴 Весьма сомнительно.",
    "🔴 Шансов меньше, чем выжить без хука!",
)
