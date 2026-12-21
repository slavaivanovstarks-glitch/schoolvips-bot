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
    "can_call_all",
    "can_manage_quotes",
    "can_analytics",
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
    "can_call_all": "Общий сбор (!общий сбор)",
    "can_manage_quotes": "Управление цитатами (запрет/удаление)",
    "can_analytics": "Отчёт админов и аналитика",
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
        "can_call_all": 0,
        "can_manage_quotes": 0,
        "can_analytics": 0,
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
        "can_call_all": 0,
        "can_manage_quotes": 0,
        "can_analytics": 0,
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
        "can_call_all": 0,
        "can_manage_quotes": 1,
        "can_analytics": 0,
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
        "can_call_all": 0,
        "can_manage_quotes": 1,
        "can_analytics": 1,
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
        "can_call_all": 1,
        "can_manage_quotes": 1,
        "can_analytics": 1,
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
        "can_call_all": 1,
        "can_manage_quotes": 1,
        "can_analytics": 1,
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

DEFAULT_BLACKJACK_COOLDOWN = 60    # 60 сек. по умолчанию (настраивается в админ-панели!)
BLACKJACK_MIN_BET = 10
BLACKJACK_MAX_BET = 100_000
DEFAULT_CROCODILE_COOLDOWN = 60  # Кулдаун игры «Крокодил» по умолчанию (настраивается владельцем)
DEFAULT_MINES_COOLDOWN = 60  # Кулдаун игры «Сапёр» по умолчанию (настраивается владельцем)
MINES_MIN_BET = 10
MINES_MAX_BET = 100_000
DEFAULT_RUSSIAN_ROULETTE_COOLDOWN = 60  # Кулдаун «Русской рулетки» по умолчанию (настраивается владельцем)
RUSSIAN_ROULETTE_MAX_BET = 100_000

CROCODILE_WORDS: tuple[str, ...] = (
    # CS 1.6 / JailBreak / Гейминг
    "граната", "снайпер", "дигл", "бронежилет", "прицел", "заложник", "сервер",
    "бунт", "надзиратель", "камера", "клавиатура", "наушники", "мышка", "монитор",
    "хедшот", "дымовуха", "нож", "патрон", "фонарик", "микрофон", "турнир",
    "киберспорт", "стример", "джойстик", "прошивка", "пинг", "побег", "тайник",
    # Животные и природа
    "крокодил", "пингвин", "хамелеон", "дельфин", "медведь", "белка", "ёжик",
    "панда", "жираф", "кенгуру", "осьминог", "бабочка", "сова", "волк", "орёл",
    "черепаха", "фламинго", "попугай", "акула", "верблюд", "радуга", "вулкан",
    "водопад", "айсберг", "молния", "ураган", "комета", "метеорит", "пустыня",
    "джунгли", "туман", "сугроб", "гроза", "закат", "космос",
    # Еда и напитки
    "шаурма", "пельмени", "пицца", "мороженое", "шоколад", "арбуз", "ананас",
    "лимон", "кофе", "попкорн", "круассан", "гамбургер", "суши", "блинчики",
    "чеснок", "огурец", "клубника", "виноград", "макароны", "компот", "торт",
    # Предметы и быт
    "холодильник", "пылесос", "зонтик", "будильник", "рюкзак", "компас", "зеркало",
    "подушка", "фонарь", "велосипед", "самокат", "скейтборд", "гитара", "барабан",
    "аккордеон", "скрипка", "телескоп", "микроскоп", "чемодан", "палатка", "костёр",
    "бинокль", "ключ", "замок", "ножницы", "отвёртка", "молоток", "лестница",
    "лифт", "светофор", "парашют", "якорь", "подводная лодка", "вертолёт", "ракета",
    "трамвай", "метро", "мост", "маяк", "фонтан", "карусель", "качели",
    # Профессии, школа, спорт и развлечения
    "программист", "космонавт", "пожарный", "хирург", "детектив", "фокусник",
    "пират", "ниндзя", "рыцарь", "робот", "призрак", "вампир", "дракон",
    "учитель", "директор", "экзамен", "перемена", "дневник", "глобус", "доска",
    "футбол", "хоккей", "бокс", "шахматы", "бильярд", "боулинг", "рыбалка",
    "охота", "путешествие", "карнавал", "фейерверк", "кинотеатр", "цирк",
    "музей", "библиотека", "стадион", "пляж", "вокзал", "аэропорт",
    # Явления, эмоции и понятия
    "сюрприз", "секрет", "удача", "победа", "дружба", "свадьба", "отпуск",
    "подарок", "загадка", "ловушка", "сокровище", "легенда", "фантазия",
    "бессонница", "ностальгия", "азарт", "интуиция", "приключение", "рекорд",
)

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
        goal="Вы — Комиссар! Каждую ночь проверяйте одного игрока, чтобы узнать его точную роль и сторону, и выведите мафию на чистую воду днём.",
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

# ==============================================================================
# Кланы SchoolVips (!клан)
# ==============================================================================
CLAN_CREATE_COST = 2500
CLAN_MAX_LEVEL = 10
CLAN_LEAVE_COOLDOWN = 24 * 3600  # 24ч анти-абуз КД после выхода/распуска клана

# Ключ роли -> (эмодзи, русское название, числовой приоритет)
CLAN_ROLES: dict[str, tuple[str, str, int]] = {
    "member": ("👤", "Участник", 1),
    "officer": ("⭐️", "Офицер", 2),
    "leader": ("👑", "Глава", 3),
}


def get_clan_max_members(level: int) -> int:
    """Лимит участников в клане на заданном уровне (1 ур. = 5, макс. 10 ур. = 32)."""
    return 5 + max(0, level - 1) * 3


def get_clan_upgrade_cost(current_level: int) -> int:
    """Стоимость улучшения клана из казны до следующего уровня (крупный вывод SV)."""
    return int(round(2500 * (1.55 ** max(1, current_level)) / 100) * 100)


def get_clan_farm_bonus_pct(level: int) -> int:
    """Пассивный бонус к доходу !ферма для участников клана (от 0% на 1 ур. до макс. +27% на 10 ур.)."""
    return min(27, max(0, (level - 1) * 3))


# ==============================================================================
# Каталог подарков (!подарки, сохраняются в профиле !кто я с указанием дарителя)
# ==============================================================================
@dataclass(frozen=True)
class GiftItem:
    gift_id: str
    name: str
    emoji: str
    price: int
    description: str


GIFT_CATALOG: dict[str, GiftItem] = {
    "roses": GiftItem(
        gift_id="roses",
        name="Розы",
        emoji="🌹",
        price=101,
        description="Красивый букет роз — приятный знак внимания в беседе.",
    ),
    "pizza": GiftItem(
        gift_id="pizza",
        name="Пицца",
        emoji="🍕",
        price=250,
        description="Горячая ароматная пицца для лучшего тиммейта на JB!",
    ),
    "diamond_ring": GiftItem(
        gift_id="diamond_ring",
        name="Кольцо с бриллиантом",
        emoji="💍",
        price=2500,
        description="Роскошное кольцо с сияющим бриллиантом — особый подарок в профиль.",
    ),
    "sv_crown": GiftItem(
        gift_id="sv_crown",
        name="Корона SchoolVips",
        emoji="👑",
        price=10000,
        description="Легендарная корона проекта SchoolVips — символ элиты беседы!",
    ),
}


# ==============================================================================
# Виртуальные бизнесы (!бизнес, !топ бизнесов) с анти-дюп балансом
# ==============================================================================
@dataclass(frozen=True)
class BusinessType:
    biz_id: str
    name: str
    emoji: str
    price: int
    base_income: int  # Базовый валовый доход за 1 сбор (раз в 12 часов)
    description: str


BUSINESS_MAX_LEVEL = 10
BUSINESS_COLLECT_COOLDOWN = 12 * 3600    # Сбор дохода строго раз в 12 часов
BUSINESS_SELL_COOLDOWN = 24 * 3600       # Анти-абуз: продать/перекупить можно не раньше 24 часов
BUSINESS_MIN_MESSAGES_TODAY = 3          # Анти-твинк: нужно минимум 3 сообщения сегодня для сбора

BUSINESS_CATALOG: dict[str, BusinessType] = {
    "buffet": BusinessType(
        biz_id="buffet",
        name="Школьный буфет",
        emoji="🥪",
        price=500,
        base_income=65,
        description="Пирожки и сок на перемене — стабильный стартовый доход.",
    ),
    "pc_club": BusinessType(
        biz_id="pc_club",
        name="Компьютерный клуб",
        emoji="🖥",
        price=1500,
        base_income=160,
        description="Ночные катки в CS 1.6 по локалке — популярное место района.",
    ),
    "gear_shop": BusinessType(
        biz_id="gear_shop",
        name="Магазин девайсов",
        emoji="🎧",
        price=4000,
        base_income=350,
        description="Игровые мышки, ковры и наушники для точных хедшотов.",
    ),
    "cs_server": BusinessType(
        biz_id="cs_server",
        name="Свой сервер CS 1.6",
        emoji="🔫",
        price=10000,
        base_income=720,
        description="Собственный раскрученный сервер с VIP-привилегиями и онлайном 32/32.",
    ),
    "esports_arena": BusinessType(
        biz_id="esports_arena",
        name="Киберспортивная арена",
        emoji="🏟",
        price=25000,
        base_income=1450,
        description="Крупные LAN-турниры и тысячи зрителей на трансляциях.",
    ),
    "sv_empire": BusinessType(
        biz_id="sv_empire",
        name="Империя SchoolVips",
        emoji="🏰",
        price=60000,
        base_income=2800,
        description="Вершина бизнеса — легендарная сеть серверов и клубов SchoolVips!",
    ),
}


def calc_business_gross_income(base_income: int, level: int) -> int:
    """Валовый доход бизнеса до налога (+20% к базе за каждый уровень прокачки)."""
    return int(round(base_income * (1.0 + 0.20 * max(0, level - 1))))


def calc_business_tax_pct(gross_income: int) -> int:
    """Прогрессивный налог/обслуживание бизнеса (анти-инфляция на высоких уровнях)."""
    if gross_income <= 400:
        return 0
    if gross_income <= 1200:
        return 8
    if gross_income <= 2500:
        return 12
    return 15


def calc_business_net_income(base_income: int, level: int) -> tuple[int, int, int]:
    """Вернуть (валовый_доход, процент_налога, чистый_доход_на_руки)."""
    gross = calc_business_gross_income(base_income, level)
    tax_pct = calc_business_tax_pct(gross)
    net = max(1, int(round(gross * (100 - tax_pct) / 100.0)))
    return gross, tax_pct, net


def calc_business_upgrade_cost(base_price: int, current_level: int) -> int:
    """Прогрессивная стоимость улучшения бизнеса до следующего уровня."""
    return max(250, int(round(base_price * 0.65 * (1.45 ** max(0, current_level - 1)) / 10) * 10))


# ==============================================================================
# Бунт на зоне (!бунт) — настройки по умолчанию (изменяются в админ-панели)
# ==============================================================================
DEFAULT_RIOT_COOLDOWN = 1800   # 30 минут общего КД на всю беседу по умолчанию
DEFAULT_RIOT_REWARD = 250      # 250 SV каждому победителю бунта по умолчанию


# ==============================================================================
# Суд SchoolVips (!суд) — роли, дела, улики и шуточные приговоры
# ==============================================================================
@dataclass(frozen=True)
class CourtRoleInfo:
    key: str
    name: str
    emoji: str
    goal: str


COURT_ROLES: dict[str, CourtRoleInfo] = {
    "judge": CourtRoleInfo(
        key="judge",
        name="Судья",
        emoji="👨‍⚖️",
        goal="Вы — Председатель Суда SchoolVips! Следите за ходом процесса, при ничьей присяжных ваш голос решающий, а при обвинительном вердикте именно вы выбираете приговор!",
    ),
    "prosecutor": CourtRoleInfo(
        key="prosecutor",
        name="Прокурор",
        emoji="💼",
        goal="Вы — Государственный обвинитель! Выступите с яркой обвинительной речью и убедите присяжных признать обвиняемого виновным!",
    ),
    "defendant": CourtRoleInfo(
        key="defendant",
        name="Обвиняемый",
        emoji="⛓",
        goal="Вы — Подсудимый! Придумайте железное алиби, оправдайтесь перед судом и убедите присяжных в своей невиновности!",
    ),
    "lawyer": CourtRoleInfo(
        key="lawyer",
        name="Адвокат",
        emoji="📜",
        goal="Вы — Адвокат защиты! Защищайте подсудимого, разбивайте аргументы прокурора и добейтесь оправдательного вердикта!",
    ),
    "witness": CourtRoleInfo(
        key="witness",
        name="Свидетель",
        emoji="🕵️",
        goal="Вы — Ключевой свидетель! Вам передана секретная улика — раскройте её во время допроса и переверните ход дела!",
    ),
    "juror": CourtRoleInfo(
        key="juror",
        name="Присяжный",
        emoji="👥",
        goal="Вы — Член жюри присяжных! Внимательно выслушайте прокурора, защиту и свидетеля, а в конце проголосуйте: Виновен или Невиновен!",
    ),
}

COURT_CASES: tuple[str, ...] = (
    "Похищение бесплатного HOOK у Саймона прямо перед началом бунта на jail_school",
    "Систематический фрикилл на первом раунде с отговоркой «у меня пинг 999 и мышка села»",
    "Незаконное сокрытие в нычке на протяжении 40 минут, пока весь сервер ждал смену карты",
    "Кража всей шаурмы из школьного буфета во время приказа Саймона «замерли и не шевелимся»",
    "Попытка выдать себя за Главного Админа и раздать всем заключённым диглы в оружейке",
    "Подброс дымовухи в карцер, из-за чего пропал начальник охраны и касса буфета",
    "Самовольный захват микрофона Саймона для включения шансона на весь сервер CS 1.6",
    "Обвинение в сговоре с ботами ради накрутки фрагов на de_dust2 в 4 часа утра",
    "Умышленный подрыв бочки рядом с мирным строем заключённых во время игры в «Светофор»",
    "Контрабанда золотых диглов в тапочках и попытка подкупить надзирателя пиццей",
    "Побег из школы через вентиляцию без разрешения дежурного по этажу",
    "Злостное кемперство на спавне и обвинение союзников в отсутствии командной игры",
    "Подмена гранат на пирожки в оружейке перед финальным раундом турнира SchoolVips",
    "Несанкционированное открытие всех камер до того, как Саймон успел сказать «здравствуйте»",
)

COURT_WITNESS_CLUES: tuple[str, ...] = (
    "🔍 Вы видели обвиняемого рядом с оружейкой за 5 секунд до инцидента, но в руках у него была только ложка.",
    "🔍 Камера видеонаблюдения зафиксировала, что обвиняемый в этот момент вообще стоял AFK в углу карты!",
    "🔍 В кармане обвиняемого нашли чек из буфета и странную записку: «Саймон ничего не заметит».",
    "🔍 По словам дежурного бота, в деле замешан сам Прокурор — обвиняемого могли подставить!",
    "🔍 Вы слышали, как обвиняемый кричал в голосовой чат: «Я сейчас такое устрою, держитесь!»",
    "🔍 На месте происшествия остались следы от хука, а у обвиняемого хук в тот день вообще не работал!",
    "🔍 Вы точно видели, как обвиняемый передавал кому-то мешок с SV-коинами за молчание.",
    "🔍 На записи демки видно, что обвиняемый случайно нажал не ту кнопку на клавиатуре.",
)

COURT_SENTENCES: tuple[tuple[str, str], ...] = (
    ("🧹 Уборка карцера", "Приговорён к 3 сменам мытья полов в карцере под присмотром Саймона!"),
    ("🔪 5 карт на ножах", "Обязан отыграть следующие 5 раундов на JB исключительно с ножом и без бунта!"),
    ("🎤 Извинения в стихах", "Приговорён сочинить торжественное извинение перед всей беседой SchoolVips!"),
    ("🍕 Угостить буфет", "Приговорён виртуально накормить пиццей всех присяжных и охранников!"),
    ("🔒 Условный срок JB", "Получает звание «Почётный рецидивист SchoolVips» до следующего заседания суда!"),
)


# ==============================================================================
# Кейсы CS 1.6 и Инвентарь (!кейс — 250 SV, честный анти-дюп баланс EV < 250 SV)
# ==============================================================================
CASE_PRICE = 250


@dataclass(frozen=True)
class CaseSkin:
    skin_id: str
    name: str
    rarity: str     # common, rare, epic, legendary, knife
    sell_price: int


SKIN_RARITIES: dict[str, tuple[str, str, int, float]] = {
    # key -> (эмодзи, название, порядок_сортировки, вес_выпадения_проценты)
    "common": ("⚪", "Обычный", 1, 56.0),
    "rare": ("🔵", "Редкий", 2, 26.0),
    "epic": ("🟣", "Эпический", 3, 12.0),
    "legendary": ("🟠", "Легендарный", 4, 4.5),
    "knife": ("🔴", "★ Тайный нож", 5, 1.5),
}

CASE_SKINS: tuple[CaseSkin, ...] = (
    # Обычные (56% — 55..95 SV)
    CaseSkin("glock_chalk", "Glock-18 | Школьный мел", "common", 55),
    CaseSkin("usp_guard", "USP | Надзиратель", "common", 65),
    CaseSkin("mp5_break", "MP5 | Перемена", "common", 75),
    CaseSkin("famas_duty", "FAMAS | Дежурный", "common", 80),
    CaseSkin("galil_cell", "Galil | Карцер", "common", 85),
    CaseSkin("p90_runner", "P90 | Побег", "common", 95),
    # Редкие (26% — 150..220 SV)
    CaseSkin("deagle_flame", "Desert Eagle | Пламя JB", "rare", 150),
    CaseSkin("ak47_rebel", "AK-47 | Бунтарь", "rare", 170),
    CaseSkin("m4a1_simon", "M4A1 | Приказ Саймона", "rare", 185),
    CaseSkin("awp_school", "AWP | Школьный снайпер", "rare", 205),
    CaseSkin("scout_hook", "Scout | Воздушный хук", "rare", 220),
    # Эпические (12% — 350..480 SV)
    CaseSkin("ak47_serpent", "AK-47 | Огненный змей", "epic", 350),
    CaseSkin("m4a1_hyper", "M4A1-S | Скоростной зверь", "epic", 390),
    CaseSkin("awp_asiimov", "AWP | Азимов", "epic", 440),
    CaseSkin("deagle_gold", "Desert Eagle | Золотой SV", "epic", 480),
    # Легендарные (4.5% — 800..1100 SV)
    CaseSkin("ak47_lotus", "AK-47 | Дикий лотос", "legendary", 800),
    CaseSkin("m4a4_howl", "M4A4 | Вой", "legendary", 950),
    CaseSkin("awp_dlore", "AWP | История о драконе", "legendary", 1100),
    # Тайные ножи (1.5% — 2200..3200 SV)
    CaseSkin("knife_daggers", "★ Тычковые ножи | SchoolVips", "knife", 2200),
    CaseSkin("knife_m9", "★ Штык-нож M9 | Кровавая паутина", "knife", 2500),
    CaseSkin("knife_butterfly", "★ Нож-бабочка | Волны", "knife", 2800),
    CaseSkin("knife_karambit", "★ Керамбит | Градиент", "knife", 3200),
)

CASE_SKINS_BY_ID: dict[str, CaseSkin] = {s.skin_id: s for s in CASE_SKINS}


def roll_case_skin() -> CaseSkin:
    """Честный взвешенный ролл скина из кейса SchoolVips."""
    import random

    rarities = list(SKIN_RARITIES.keys())
    weights = [SKIN_RARITIES[r][3] for r in rarities]
    chosen_rarity = random.choices(rarities, weights=weights, k=1)[0]
    pool = [s for s in CASE_SKINS if s.rarity == chosen_rarity]
    return random.choice(pool)


# ==============================================================================
# Автомодерация (Анти-реклама и Стоп-слова)
# ==============================================================================
AUTOMOD_ACTIONS: tuple[str, ...] = ("delete", "warn", "mute")
AUTOMOD_ACTION_LABELS: dict[str, str] = {
    "delete": "🗑 Только удалить",
    "warn": "⚠️ Удалить + Пред",
    "mute": "🔇 Удалить + Мут (15м)",
}


# ==============================================================================
# Цитатник, Дни рождения, Признания, Угадайка (1–10) и Ачивки
# ==============================================================================
QUOTE_ADD_COOLDOWN_SECONDS = 60        # Анти-флуд: 1 минута между добавлением цитат
CONFESSION_COOLDOWN_SECONDS = 600      # 10 минут между анонимными признаниями
BIRTHDAY_BONUS_SV = 150
BIRTHDAY_BONUS_XP = 5

GUESS_MIN_BET = 10
GUESS_MAX_BET = 100_000
GUESS_MULTIPLIER = 1.5                 # Коэффициент выигрыша 1.5 (ставка 50 -> возврат 75 SV)


@dataclass(frozen=True)
class AchievementInfo:
    ach_id: str
    emoji: str
    title: str
    description: str
    reward_sv: int
    reward_xp: int


ACHIEVEMENTS: dict[str, AchievementInfo] = {
    "first_steps": AchievementInfo(
        ach_id="first_steps",
        emoji="🐣",
        title="Первые шаги",
        description="Написать 10 сообщений в беседе SchoolVips",
        reward_sv=50,
        reward_xp=2,
    ),
    "chatterbox": AchievementInfo(
        ach_id="chatterbox",
        emoji="💬",
        title="Душа компании",
        description="Написать 250 сообщений в беседе",
        reward_sv=200,
        reward_xp=5,
    ),
    "veteran": AchievementInfo(
        ach_id="veteran",
        emoji="🏛",
        title="Ветеран беседы",
        description="Написать 1 000 сообщений в беседе",
        reward_sv=500,
        reward_xp=10,
    ),
    "night_owl": AchievementInfo(
        ach_id="night_owl",
        emoji="🦉",
        title="Ночной дозор",
        description="Проявить активность в беседе ночью (00:00–04:59 МСК)",
        reward_sv=100,
        reward_xp=3,
    ),
    "rich_sv": AchievementInfo(
        ach_id="rich_sv",
        emoji="💰",
        title="Мажор SchoolVips",
        description="Накопить 5 000 SV-коинов на балансе",
        reward_sv=150,
        reward_xp=5,
    ),
    "clan_member": AchievementInfo(
        ach_id="clan_member",
        emoji="🏴",
        title="Боец клана",
        description="Создать клан или вступить в клан беседы",
        reward_sv=100,
        reward_xp=3,
    ),
    "business_owner": AchievementInfo(
        ach_id="business_owner",
        emoji="🏢",
        title="Бизнесмен SV",
        description="Открыть собственный виртуальный бизнес",
        reward_sv=100,
        reward_xp=3,
    ),
    "knife_owner": AchievementInfo(
        ach_id="knife_owner",
        emoji="🔴",
        title="Счастливый ножевик",
        description="Выбить и хранить ★ Тайный нож из кейса CS 1.6",
        reward_sv=300,
        reward_xp=8,
    ),
    "family_person": AchievementInfo(
        ach_id="family_person",
        emoji="💍",
        title="Семьянин",
        description="Вступить в брак в беседе",
        reward_sv=100,
        reward_xp=3,
    ),
    "pet_lover": AchievementInfo(
        ach_id="pet_lover",
        emoji="🐾",
        title="Заботливый хозяин",
        description="Завести своего питомца",
        reward_sv=75,
        reward_xp=2,
    ),
    "gift_star": AchievementInfo(
        ach_id="gift_star",
        emoji="🎁",
        title="Любимчик чата",
        description="Получить 3 или более подарков в свой профиль",
        reward_sv=150,
        reward_xp=4,
    ),
    "rep_hero": AchievementInfo(
        ach_id="rep_hero",
        emoji="❤️",
        title="Уважаемый игрок",
        description="Набрать 10+ очков репутации в беседе",
        reward_sv=200,
        reward_xp=5,
    ),
}
