"""Асинхронная база данных SQLite (aiosqlite) для SchoolVips | Менеджер."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from utils.constants import (
    CREATOR_RANK_LEVEL,
    DEFAULT_DAILY_COINS,
    DEFAULT_DAILY_XP,
    DEFAULT_RANKS,
    DEFAULT_SERVERS,
    MEMBER_RANK_LEVEL,
    PERMISSION_KEYS,
)
from utils.formatting import MSK_TZ, calculate_level

_ALLOWED_CHAT_FIELDS = {
    "title",
    "owner_id",
    "welcome_enabled",
    "welcome_text",
    "rules_text",
    "daily_xp",
    "daily_coins",
    "chat_xp_amount",
    "chat_coins_amount",
    "chat_reward_cooldown",
    "max_warns",
    "warn_action",
    "warn_mute_seconds",
    "fun_enabled",
    "marriages_enabled",
    "voice_to_text_enabled",
    "blackjack_cooldown",
    "crocodile_cooldown",
    "last_crocodile_at",
    "mines_cooldown",
    "russian_roulette_cooldown",
    "last_russian_roulette_at",
    "riot_cooldown",
    "last_riot_at",
    "riot_reward",
    "anti_ad_enabled",
    "anti_ad_action",
    "anti_ad_mute_seconds",
    "anti_ad_whitelist",
    "stopwords_enabled",
    "stopwords_action",
    "stopwords_mute_seconds",
    "automod_exempt_rank",
    "log_chat_id",
    "captcha_enabled",
    "new_year_enabled",
    "new_year_text",
    "new_year_photo_id",
    "new_year_last_sent_year",
}

_ALLOWED_MEMBER_FIELDS = {
    "rank_level",
    "nickname",
    "xp",
    "balance",
    "reputation",
    "messages_total",
    "messages_today",
    "messages_day_key",
    "warns_count",
    "rps_wins",
    "rps_losses",
    "last_daily_at",
    "daily_streak",
    "last_farm_at",
    "last_roulette_at",
    "last_blackjack_at",
    "last_mines_at",
    "last_clan_left_at",
    "last_business_sold_at",
    "quote_ban_until",
    "last_quote_at",
    "birth_day",
    "birth_month",
    "last_bday_greet_year",
    "confession_banned",
    "last_confession_at",
    "automod_exempt",
    "last_chat_reward_at",
    "last_rep_given_at",
    "last_seen_at",
}

_ALLOWED_PET_FIELDS = {
    "species_id",
    "nickname",
    "level",
    "xp",
    "satiety",
    "last_fed_at",
    "last_walk_at",
}

_ALLOWED_TOP_ORDERS = {
    "xp": "cm.xp DESC, cm.messages_total DESC",
    "balance": "cm.balance DESC, cm.xp DESC",
    "messages_total": "cm.messages_total DESC, cm.xp DESC",
    "messages_today": "cm.messages_today DESC, cm.messages_total DESC",
    "reputation": "cm.reputation DESC, cm.xp DESC",
    "rps_wins": "cm.rps_wins DESC, cm.xp DESC",
}


class Database:
    """Асинхронный менеджер SQLite-базы бота."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База данных не инициализирована. Вызовите await db.connect().")
        return self._conn

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._create_tables()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _create_tables(self) -> None:
        await self.conn.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                owner_id INTEGER DEFAULT NULL,
                welcome_enabled INTEGER NOT NULL DEFAULT 1,
                welcome_text TEXT DEFAULT NULL,
                rules_text TEXT DEFAULT NULL,
                daily_xp INTEGER NOT NULL DEFAULT {DEFAULT_DAILY_XP},
                daily_coins INTEGER NOT NULL DEFAULT {DEFAULT_DAILY_COINS},
                chat_xp_amount INTEGER NOT NULL DEFAULT 1,
                chat_coins_amount INTEGER NOT NULL DEFAULT 2,
                chat_reward_cooldown INTEGER NOT NULL DEFAULT 60,
                max_warns INTEGER NOT NULL DEFAULT 3,
                warn_action TEXT NOT NULL DEFAULT 'mute',
                warn_mute_seconds INTEGER NOT NULL DEFAULT 86400,
                fun_enabled INTEGER NOT NULL DEFAULT 1,
                marriages_enabled INTEGER NOT NULL DEFAULT 1,
                voice_to_text_enabled INTEGER NOT NULL DEFAULT 1,
                blackjack_cooldown INTEGER NOT NULL DEFAULT 60,
                crocodile_cooldown INTEGER NOT NULL DEFAULT 60,
                last_crocodile_at INTEGER NOT NULL DEFAULT 0,
                mines_cooldown INTEGER NOT NULL DEFAULT 60,
                russian_roulette_cooldown INTEGER NOT NULL DEFAULT 60,
                last_russian_roulette_at INTEGER NOT NULL DEFAULT 0,
                riot_cooldown INTEGER NOT NULL DEFAULT 1800,
                last_riot_at INTEGER NOT NULL DEFAULT 0,
                riot_reward INTEGER NOT NULL DEFAULT 250,
                anti_ad_enabled INTEGER NOT NULL DEFAULT 0,
                anti_ad_action TEXT NOT NULL DEFAULT 'delete',
                anti_ad_mute_seconds INTEGER NOT NULL DEFAULT 900,
                anti_ad_whitelist TEXT NOT NULL DEFAULT '',
                stopwords_enabled INTEGER NOT NULL DEFAULT 0,
                stopwords_action TEXT NOT NULL DEFAULT 'delete',
                stopwords_mute_seconds INTEGER NOT NULL DEFAULT 900,
                automod_exempt_rank INTEGER NOT NULL DEFAULT 1,
                log_chat_id INTEGER DEFAULT NULL,
                captcha_enabled INTEGER NOT NULL DEFAULT 1,
                new_year_enabled INTEGER NOT NULL DEFAULT 1,
                new_year_text TEXT DEFAULT NULL,
                new_year_photo_id TEXT DEFAULT NULL,
                new_year_last_sent_year INTEGER NOT NULL DEFAULT 0,
                default_servers_seeded INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT NULL,
                username_display TEXT DEFAULT NULL,
                first_name TEXT NOT NULL DEFAULT '',
                last_name TEXT NOT NULL DEFAULT '',
                full_name TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);

            CREATE TABLE IF NOT EXISTS chat_members (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                rank_level INTEGER NOT NULL DEFAULT 0,
                nickname TEXT DEFAULT NULL,
                xp INTEGER NOT NULL DEFAULT 0,
                balance INTEGER NOT NULL DEFAULT 100,
                reputation INTEGER NOT NULL DEFAULT 0,
                messages_total INTEGER NOT NULL DEFAULT 0,
                messages_today INTEGER NOT NULL DEFAULT 0,
                messages_day_key TEXT NOT NULL DEFAULT '',
                warns_count INTEGER NOT NULL DEFAULT 0,
                rps_wins INTEGER NOT NULL DEFAULT 0,
                rps_losses INTEGER NOT NULL DEFAULT 0,
                last_daily_at INTEGER NOT NULL DEFAULT 0,
                daily_streak INTEGER NOT NULL DEFAULT 0,
                last_farm_at INTEGER NOT NULL DEFAULT 0,
                last_roulette_at INTEGER NOT NULL DEFAULT 0,
                last_blackjack_at INTEGER NOT NULL DEFAULT 0,
                last_mines_at INTEGER NOT NULL DEFAULT 0,
                last_clan_left_at INTEGER NOT NULL DEFAULT 0,
                last_business_sold_at INTEGER NOT NULL DEFAULT 0,
                quote_ban_until INTEGER NOT NULL DEFAULT 0,
                last_quote_at INTEGER NOT NULL DEFAULT 0,
                birth_day INTEGER DEFAULT NULL,
                birth_month INTEGER DEFAULT NULL,
                last_bday_greet_year INTEGER NOT NULL DEFAULT 0,
                confession_banned INTEGER NOT NULL DEFAULT 0,
                last_confession_at INTEGER NOT NULL DEFAULT 0,
                automod_exempt INTEGER NOT NULL DEFAULT 0,
                last_chat_reward_at INTEGER NOT NULL DEFAULT 0,
                last_rep_given_at INTEGER NOT NULL DEFAULT 0,
                joined_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_cm_chat_xp ON chat_members(chat_id, xp DESC);
            CREATE INDEX IF NOT EXISTS idx_cm_chat_bal ON chat_members(chat_id, balance DESC);

            CREATE TABLE IF NOT EXISTS ranks (
                chat_id INTEGER NOT NULL,
                level INTEGER NOT NULL,
                name TEXT NOT NULL,
                emoji TEXT NOT NULL DEFAULT '⭐️',
                can_delete INTEGER NOT NULL DEFAULT 0,
                can_mute INTEGER NOT NULL DEFAULT 0,
                can_warn INTEGER NOT NULL DEFAULT 0,
                can_kick INTEGER NOT NULL DEFAULT 0,
                can_ban INTEGER NOT NULL DEFAULT 0,
                can_set_welcome INTEGER NOT NULL DEFAULT 0,
                can_set_rules INTEGER NOT NULL DEFAULT 0,
                can_manage_ranks INTEGER NOT NULL DEFAULT 0,
                can_pin INTEGER NOT NULL DEFAULT 0,
                can_notes INTEGER NOT NULL DEFAULT 0,
                can_call_all INTEGER NOT NULL DEFAULT 0,
                can_manage_quotes INTEGER NOT NULL DEFAULT 0,
                can_analytics INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, level)
            );

            CREATE TABLE IF NOT EXISTS punishments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                moderator_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                duration_seconds INTEGER DEFAULT NULL,
                expires_at INTEGER DEFAULT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_punishments_active
                ON punishments(chat_id, action, is_active);
            CREATE INDEX IF NOT EXISTS idx_punishments_expires
                ON punishments(is_active, expires_at);

            CREATE TABLE IF NOT EXISTS marriages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user1_id INTEGER NOT NULL,
                user2_id INTEGER NOT NULL,
                married_at INTEGER NOT NULL,
                last_wedding_night_at INTEGER NOT NULL DEFAULT 0,
                wedding_nights_count INTEGER NOT NULL DEFAULT 0,
                UNIQUE (chat_id, user1_id),
                UNIQUE (chat_id, user2_id)
            );
            CREATE INDEX IF NOT EXISTS idx_marriages_chat ON marriages(chat_id, married_at ASC);

            CREATE TABLE IF NOT EXISTS children (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                marriage_id INTEGER NOT NULL UNIQUE,
                name TEXT NOT NULL,
                gender TEXT NOT NULL DEFAULT 'boy',
                satiety INTEGER NOT NULL DEFAULT 100,
                happiness INTEGER NOT NULL DEFAULT 100,
                last_fed_at INTEGER NOT NULL DEFAULT 0,
                last_walk_at INTEGER NOT NULL DEFAULT 0,
                last_decay_at INTEGER NOT NULL,
                warned_low INTEGER NOT NULL DEFAULT 0,
                born_at INTEGER NOT NULL,
                FOREIGN KEY (marriage_id) REFERENCES marriages(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_children_chat ON children(chat_id);

            CREATE TABLE IF NOT EXISTS mafia_preset_roles (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role_key TEXT NOT NULL,
                set_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS pets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                species_id TEXT NOT NULL,
                nickname TEXT NOT NULL,
                level INTEGER NOT NULL DEFAULT 1,
                xp INTEGER NOT NULL DEFAULT 0,
                satiety INTEGER NOT NULL DEFAULT 100,
                last_fed_at INTEGER NOT NULL DEFAULT 0,
                last_walk_at INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                UNIQUE (chat_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_pets_chat_lvl ON pets(chat_id, level DESC, xp DESC);

            CREATE TABLE IF NOT EXISTS game_servers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                host TEXT NOT NULL,
                port INTEGER NOT NULL DEFAULT 27015,
                custom_name TEXT NOT NULL DEFAULT '',
                position INTEGER NOT NULL DEFAULT 1,
                added_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE (chat_id, host, port)
            );

            CREATE TABLE IF NOT EXISTS notes (
                chat_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                content TEXT NOT NULL,
                created_by INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, name)
            );

            CREATE TABLE IF NOT EXISTS clans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                name_lower TEXT NOT NULL,
                tag TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                leader_id INTEGER NOT NULL,
                level INTEGER NOT NULL DEFAULT 1,
                treasury INTEGER NOT NULL DEFAULT 0,
                total_donated INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                UNIQUE (chat_id, name_lower)
            );
            CREATE INDEX IF NOT EXISTS idx_clans_chat_lvl
                ON clans(chat_id, level DESC, treasury DESC, total_donated DESC);

            CREATE TABLE IF NOT EXISTS clan_members (
                chat_id INTEGER NOT NULL,
                clan_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                donated INTEGER NOT NULL DEFAULT 0,
                joined_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id),
                FOREIGN KEY (clan_id) REFERENCES clans(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_clan_members_clan ON clan_members(clan_id);

            CREATE TABLE IF NOT EXISTS user_gifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                recipient_id INTEGER NOT NULL,
                sender_id INTEGER NOT NULL,
                sender_name TEXT NOT NULL DEFAULT '',
                gift_id TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_user_gifts_rec
                ON user_gifts(chat_id, recipient_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS businesses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                biz_id TEXT NOT NULL,
                custom_name TEXT NOT NULL DEFAULT '',
                level INTEGER NOT NULL DEFAULT 1,
                last_collect_at INTEGER NOT NULL,
                total_earned INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                UNIQUE (chat_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_businesses_chat_lvl
                ON businesses(chat_id, level DESC, total_earned DESC);

            CREATE TABLE IF NOT EXISTS court_preset_roles (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role_key TEXT NOT NULL,
                set_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS user_inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                skin_id TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_user_inv_owner
                ON user_inventory(chat_id, user_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS chat_stopwords (
                chat_id INTEGER NOT NULL,
                word TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, word)
            );

            CREATE TABLE IF NOT EXISTS admin_log_recipients (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                added_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS chat_quotes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                author_id INTEGER DEFAULT NULL,
                author_name TEXT NOT NULL DEFAULT '',
                quote_text TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_quotes_chat ON chat_quotes(chat_id, id DESC);

            CREATE TABLE IF NOT EXISTS user_achievements (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                ach_id TEXT NOT NULL,
                unlocked_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id, ach_id)
            );

            CREATE TABLE IF NOT EXISTS chat_hourly_stats (
                chat_id INTEGER NOT NULL,
                day_key TEXT NOT NULL,
                hour_msk INTEGER NOT NULL,
                messages_count INTEGER NOT NULL DEFAULT 0,
                joins_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, day_key, hour_msk)
            );
            CREATE INDEX IF NOT EXISTS idx_hourly_chat_day ON chat_hourly_stats(chat_id, day_key);

            CREATE TABLE IF NOT EXISTS aim_records (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                best_score INTEGER NOT NULL DEFAULT 0,
                best_accuracy INTEGER NOT NULL DEFAULT 0,
                best_headshots INTEGER NOT NULL DEFAULT 0,
                best_reaction_ms INTEGER NOT NULL DEFAULT 0,
                best_combo INTEGER NOT NULL DEFAULT 0,
                games_played INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_aim_chat_score ON aim_records(chat_id, best_score DESC);
            """
        )
        # Безопасная миграция для уже существующих БД
        cur = await self.conn.execute("PRAGMA table_info(chats)")
        chat_cols = {row["name"] for row in await cur.fetchall()}
        if "default_servers_seeded" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN default_servers_seeded INTEGER NOT NULL DEFAULT 0"
            )
        if "voice_to_text_enabled" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN voice_to_text_enabled INTEGER NOT NULL DEFAULT 1"
            )
        if "blackjack_cooldown" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN blackjack_cooldown INTEGER NOT NULL DEFAULT 60"
            )
        if "crocodile_cooldown" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN crocodile_cooldown INTEGER NOT NULL DEFAULT 60"
            )
        if "last_crocodile_at" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN last_crocodile_at INTEGER NOT NULL DEFAULT 0"
            )
        if "mines_cooldown" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN mines_cooldown INTEGER NOT NULL DEFAULT 60"
            )
        if "russian_roulette_cooldown" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN russian_roulette_cooldown INTEGER NOT NULL DEFAULT 60"
            )
        if "last_russian_roulette_at" not in chat_cols:
            await self.conn.execute(
                "ALTER TABLE chats ADD COLUMN last_russian_roulette_at INTEGER NOT NULL DEFAULT 0"
            )
        new_chat_migrations = (
            ("riot_cooldown", "INTEGER NOT NULL DEFAULT 1800"),
            ("last_riot_at", "INTEGER NOT NULL DEFAULT 0"),
            ("riot_reward", "INTEGER NOT NULL DEFAULT 250"),
            ("anti_ad_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("anti_ad_action", "TEXT NOT NULL DEFAULT 'delete'"),
            ("anti_ad_mute_seconds", "INTEGER NOT NULL DEFAULT 900"),
            ("anti_ad_whitelist", "TEXT NOT NULL DEFAULT ''"),
            ("stopwords_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("stopwords_action", "TEXT NOT NULL DEFAULT 'delete'"),
            ("stopwords_mute_seconds", "INTEGER NOT NULL DEFAULT 900"),
            ("automod_exempt_rank", "INTEGER NOT NULL DEFAULT 1"),
            ("log_chat_id", "INTEGER DEFAULT NULL"),
            ("captcha_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("new_year_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("new_year_text", "TEXT DEFAULT NULL"),
            ("new_year_photo_id", "TEXT DEFAULT NULL"),
            ("new_year_last_sent_year", "INTEGER NOT NULL DEFAULT 0"),
        )
        for col_name, col_ddl in new_chat_migrations:
            if col_name not in chat_cols:
                await self.conn.execute(
                    f"ALTER TABLE chats ADD COLUMN {col_name} {col_ddl}"
                )
        cur_ranks = await self.conn.execute("PRAGMA table_info(ranks)")
        rank_cols = {row["name"] for row in await cur_ranks.fetchall()}
        if "can_call_all" not in rank_cols:
            await self.conn.execute(
                "ALTER TABLE ranks ADD COLUMN can_call_all INTEGER NOT NULL DEFAULT 0"
            )
            # Выдаём право по умолчанию Зам. создателя (4) и Создателю (100)
            await self.conn.execute(
                "UPDATE ranks SET can_call_all = 1 WHERE level IN (4, ?)",
                (CREATOR_RANK_LEVEL,),
            )
        if "can_manage_quotes" not in rank_cols:
            await self.conn.execute(
                "ALTER TABLE ranks ADD COLUMN can_manage_quotes INTEGER NOT NULL DEFAULT 0"
            )
            await self.conn.execute(
                "UPDATE ranks SET can_manage_quotes = 1 WHERE level >= 2 OR level = ?",
                (CREATOR_RANK_LEVEL,),
            )
        if "can_analytics" not in rank_cols:
            await self.conn.execute(
                "ALTER TABLE ranks ADD COLUMN can_analytics INTEGER NOT NULL DEFAULT 0"
            )
            await self.conn.execute(
                "UPDATE ranks SET can_analytics = 1 WHERE level >= 3 OR level = ?",
                (CREATOR_RANK_LEVEL,),
            )
        cur_cm = await self.conn.execute("PRAGMA table_info(chat_members)")
        cm_cols = {row["name"] for row in await cur_cm.fetchall()}
        new_cm_migrations = (
            ("nickname", "TEXT DEFAULT NULL"),
            ("last_roulette_at", "INTEGER NOT NULL DEFAULT 0"),
            ("last_blackjack_at", "INTEGER NOT NULL DEFAULT 0"),
            ("last_mines_at", "INTEGER NOT NULL DEFAULT 0"),
            ("last_clan_left_at", "INTEGER NOT NULL DEFAULT 0"),
            ("last_business_sold_at", "INTEGER NOT NULL DEFAULT 0"),
            ("quote_ban_until", "INTEGER NOT NULL DEFAULT 0"),
            ("last_quote_at", "INTEGER NOT NULL DEFAULT 0"),
            ("birth_day", "INTEGER DEFAULT NULL"),
            ("birth_month", "INTEGER DEFAULT NULL"),
            ("last_bday_greet_year", "INTEGER NOT NULL DEFAULT 0"),
            ("confession_banned", "INTEGER NOT NULL DEFAULT 0"),
            ("last_confession_at", "INTEGER NOT NULL DEFAULT 0"),
            ("automod_exempt", "INTEGER NOT NULL DEFAULT 0"),
        )
        for col_name, col_ddl in new_cm_migrations:
            if col_name not in cm_cols:
                await self.conn.execute(
                    f"ALTER TABLE chat_members ADD COLUMN {col_name} {col_ddl}"
                )
        cur_mar = await self.conn.execute("PRAGMA table_info(marriages)")
        mar_cols = {row["name"] for row in await cur_mar.fetchall()}
        if "last_wedding_night_at" not in mar_cols:
            await self.conn.execute(
                "ALTER TABLE marriages ADD COLUMN last_wedding_night_at INTEGER NOT NULL DEFAULT 0"
            )
        if "wedding_nights_count" not in mar_cols:
            await self.conn.execute(
                "ALTER TABLE marriages ADD COLUMN wedding_nights_count INTEGER NOT NULL DEFAULT 0"
            )
        await self.conn.commit()

    # ==========================================================================
    # Беседы (chats)
    # ==========================================================================
    async def ensure_chat(
        self, chat_id: int, title: str = "", owner_id: int | None = None
    ) -> dict[str, Any]:
        now = int(time.time())
        cur = await self.conn.execute("SELECT * FROM chats WHERE chat_id = ?", (chat_id,))
        row = await cur.fetchone()
        if row is None:
            await self.conn.execute(
                """
                INSERT INTO chats (chat_id, title, owner_id, default_servers_seeded, created_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                (chat_id, title or "", owner_id, now),
            )
            await self.seed_default_ranks(chat_id)
            await self.seed_default_servers(chat_id)
            await self.conn.commit()
            cur = await self.conn.execute("SELECT * FROM chats WHERE chat_id = ?", (chat_id,))
            row = await cur.fetchone()
        else:
            if not row["default_servers_seeded"]:
                await self.seed_default_servers(chat_id)
                await self.conn.execute(
                    "UPDATE chats SET default_servers_seeded = 1 WHERE chat_id = ?",
                    (chat_id,),
                )
                await self.conn.commit()
            updates: dict[str, Any] = {}
            if title and title != row["title"]:
                updates["title"] = title
            if owner_id is not None and owner_id != row["owner_id"]:
                updates["owner_id"] = owner_id
            if updates:
                await self.update_chat_fields(chat_id, **updates)
            cur = await self.conn.execute("SELECT * FROM chats WHERE chat_id = ?", (chat_id,))
            row = await cur.fetchone()
        return dict(row)

    async def seed_default_servers(self, chat_id: int) -> None:
        """Добавить стандартные серверы проекта SchoolVips (если их ещё нет в списке)."""
        now = int(time.time())
        for idx, srv in enumerate(DEFAULT_SERVERS, start=1):
            await self.conn.execute(
                """
                INSERT OR IGNORE INTO game_servers (
                    chat_id, host, port, custom_name, position, added_by, created_at
                ) VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    chat_id,
                    srv["host"].strip().lower(),
                    int(srv["port"]),
                    srv.get("custom_name", "").strip(),
                    idx,
                    now,
                ),
            )

    async def get_chat(self, chat_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM chats WHERE chat_id = ?", (chat_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def update_chat_fields(self, chat_id: int, **kwargs: Any) -> None:
        valid = {k: v for k, v in kwargs.items() if k in _ALLOWED_CHAT_FIELDS}
        if not valid:
            return
        clauses = ", ".join(f"{col} = ?" for col in valid)
        values = list(valid.values()) + [chat_id]
        await self.conn.execute(f"UPDATE chats SET {clauses} WHERE chat_id = ?", values)
        await self.conn.commit()

    async def list_chats(self) -> list[dict[str, Any]]:
        cur = await self.conn.execute("SELECT * FROM chats ORDER BY created_at ASC")
        return [dict(r) for r in await cur.fetchall()]

    async def get_owner_chats(self, user_id: int, global_owner_ids: set[int]) -> list[dict[str, Any]]:
        if user_id in global_owner_ids:
            return await self.list_chats()
        cur = await self.conn.execute(
            "SELECT * FROM chats WHERE owner_id = ? ORDER BY created_at ASC",
            (user_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_chat_stats(self, chat_id: int) -> dict[str, int]:
        stats: dict[str, int] = {}
        queries = {
            "members": ("SELECT COUNT(*) FROM chat_members WHERE chat_id = ?", (chat_id,)),
            "messages": (
                "SELECT COALESCE(SUM(messages_total), 0) FROM chat_members WHERE chat_id = ?",
                (chat_id,),
            ),
            "marriages": ("SELECT COUNT(*) FROM marriages WHERE chat_id = ?", (chat_id,)),
            "pets": ("SELECT COUNT(*) FROM pets WHERE chat_id = ?", (chat_id,)),
            "active_bans": (
                "SELECT COUNT(*) FROM punishments WHERE chat_id = ? AND action = 'ban' AND is_active = 1",
                (chat_id,),
            ),
            "active_mutes": (
                "SELECT COUNT(*) FROM punishments WHERE chat_id = ? AND action = 'mute' AND is_active = 1",
                (chat_id,),
            ),
            "servers": ("SELECT COUNT(*) FROM game_servers WHERE chat_id = ?", (chat_id,)),
            "notes": ("SELECT COUNT(*) FROM notes WHERE chat_id = ?", (chat_id,)),
        }
        for key, (sql, params) in queries.items():
            cur = await self.conn.execute(sql, params)
            val = await cur.fetchone()
            stats[key] = int(val[0]) if val else 0
        return stats

    # ==========================================================================
    # Пользователи и участники беседы
    # ==========================================================================
    async def upsert_user(
        self,
        user_id: int,
        username: str | None,
        first_name: str,
        last_name: str | None,
        full_name: str,
    ) -> None:
        now = int(time.time())
        uname_clean = username.lstrip("@").lower() if username else None
        uname_display = username.lstrip("@") if username else None
        await self.conn.execute(
            """
            INSERT INTO users (user_id, username, username_display, first_name, last_name, full_name, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                username_display = excluded.username_display,
                first_name = excluded.first_name,
                last_name = excluded.last_name,
                full_name = excluded.full_name,
                updated_at = excluded.updated_at
            """,
            (user_id, uname_clean, uname_display, first_name or "", last_name or "", full_name or "", now),
        )
        await self.conn.commit()

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def find_user_by_username(self, username: str) -> dict[str, Any] | None:
        clean = username.strip().lstrip("@").lower()
        if not clean:
            return None
        cur = await self.conn.execute(
            "SELECT * FROM users WHERE username = ? ORDER BY updated_at DESC LIMIT 1",
            (clean,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def ensure_member(self, chat_id: int, user_id: int) -> dict[str, Any]:
        now = int(time.time())
        day_key = datetime.fromtimestamp(now, tz=MSK_TZ).strftime("%Y-%m-%d")
        cur = await self.conn.execute(
            "SELECT * FROM chat_members WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            await self.conn.execute(
                """
                INSERT INTO chat_members (chat_id, user_id, messages_day_key, joined_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (chat_id, user_id, day_key, now, now),
            )
            await self.conn.commit()
            cur = await self.conn.execute(
                "SELECT * FROM chat_members WHERE chat_id = ? AND user_id = ?",
                (chat_id, user_id),
            )
            row = await cur.fetchone()
        return dict(row)

    async def get_member(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM chat_members WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_member_with_user(self, chat_id: int, user_id: int) -> dict[str, Any]:
        await self.ensure_member(chat_id, user_id)
        cur = await self.conn.execute(
            """
            SELECT cm.*, u.username, u.username_display, u.first_name, u.last_name, u.full_name
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ? AND cm.user_id = ?
            """,
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        return dict(row)

    async def list_recent_members(
        self, chat_id: int, limit: int = 10, offset: int = 0
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.*, u.username, u.username_display, u.full_name
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ?
            ORDER BY cm.last_seen_at DESC
            LIMIT ? OFFSET ?
            """,
            (chat_id, limit, offset),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def list_all_chat_members(self, chat_id: int) -> list[dict[str, Any]]:
        """Все зарегистрированные участники беседы (для команды !общий сбор)."""
        cur = await self.conn.execute(
            """
            SELECT cm.user_id, cm.nickname, u.full_name, u.username_display
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ?
            ORDER BY cm.last_seen_at DESC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def set_member_fields(self, chat_id: int, user_id: int, **kwargs: Any) -> None:
        valid = {k: v for k, v in kwargs.items() if k in _ALLOWED_MEMBER_FIELDS}
        if not valid:
            return
        await self.ensure_member(chat_id, user_id)
        clauses = ", ".join(f"{col} = ?" for col in valid)
        values = list(valid.values()) + [chat_id, user_id]
        await self.conn.execute(
            f"UPDATE chat_members SET {clauses} WHERE chat_id = ? AND user_id = ?",
            values,
        )
        await self.conn.commit()

    async def record_message_activity(
        self, chat_id: int, user_id: int, now_ts: int | None = None
    ) -> tuple[bool, int, int, bool]:
        """
        Учёт сообщения участника и начисление небольшого XP/SV с антиспам-кулдауном.
        Возвращает: (rewarded, gained_xp, gained_coins, leveled_up).
        """
        now = now_ts or int(time.time())
        day_key = datetime.fromtimestamp(now, tz=MSK_TZ).strftime("%Y-%m-%d")
        chat = await self.ensure_chat(chat_id)
        member = await self.ensure_member(chat_id, user_id)

        messages_today = (
            member["messages_today"] + 1 if member["messages_day_key"] == day_key else 1
        )
        messages_total = member["messages_total"] + 1

        cooldown = max(5, int(chat["chat_reward_cooldown"]))
        rewarded = (now - int(member["last_chat_reward_at"])) >= cooldown
        gained_xp = int(chat["chat_xp_amount"]) if rewarded else 0
        gained_coins = int(chat["chat_coins_amount"]) if rewarded else 0

        old_level = calculate_level(member["xp"])[0]
        new_xp = member["xp"] + gained_xp
        new_balance = member["balance"] + gained_coins
        new_level = calculate_level(new_xp)[0]
        leveled_up = rewarded and new_level > old_level

        await self.conn.execute(
            """
            UPDATE chat_members
            SET messages_total = ?,
                messages_today = ?,
                messages_day_key = ?,
                xp = ?,
                balance = ?,
                last_chat_reward_at = ?,
                last_seen_at = ?
            WHERE chat_id = ? AND user_id = ?
            """,
            (
                messages_total,
                messages_today,
                day_key,
                new_xp,
                new_balance,
                now if rewarded else member["last_chat_reward_at"],
                now,
                chat_id,
                user_id,
            ),
        )
        await self.conn.commit()
        return rewarded, gained_xp, gained_coins, leveled_up

    async def add_xp(self, chat_id: int, user_id: int, delta: int) -> tuple[int, int, bool]:
        """Добавить или отнять опыт. Возвращает (new_xp, new_level, leveled_up)."""
        member = await self.ensure_member(chat_id, user_id)
        old_level = calculate_level(member["xp"])[0]
        new_xp = max(0, int(member["xp"]) + int(delta))
        new_level = calculate_level(new_xp)[0]
        await self.conn.execute(
            "UPDATE chat_members SET xp = ? WHERE chat_id = ? AND user_id = ?",
            (new_xp, chat_id, user_id),
        )
        await self.conn.commit()
        return new_xp, new_level, new_level > old_level

    async def set_xp(self, chat_id: int, user_id: int, new_xp: int) -> tuple[int, int]:
        await self.ensure_member(chat_id, user_id)
        safe_xp = max(0, int(new_xp))
        new_level = calculate_level(safe_xp)[0]
        await self.conn.execute(
            "UPDATE chat_members SET xp = ? WHERE chat_id = ? AND user_id = ?",
            (safe_xp, chat_id, user_id),
        )
        await self.conn.commit()
        return safe_xp, new_level

    async def add_balance(self, chat_id: int, user_id: int, delta: int) -> int:
        member = await self.ensure_member(chat_id, user_id)
        new_bal = max(0, int(member["balance"]) + int(delta))
        await self.conn.execute(
            "UPDATE chat_members SET balance = ? WHERE chat_id = ? AND user_id = ?",
            (new_bal, chat_id, user_id),
        )
        await self.conn.commit()
        return new_bal

    async def set_balance(self, chat_id: int, user_id: int, amount: int) -> int:
        await self.ensure_member(chat_id, user_id)
        safe_bal = max(0, int(amount))
        await self.conn.execute(
            "UPDATE chat_members SET balance = ? WHERE chat_id = ? AND user_id = ?",
            (safe_bal, chat_id, user_id),
        )
        await self.conn.commit()
        return safe_bal

    async def transfer_balance(
        self, chat_id: int, from_user_id: int, to_user_id: int, amount: int
    ) -> bool:
        """Атомарный перевод SV-коинов между участниками."""
        if amount <= 0 or from_user_id == to_user_id:
            return False
        sender = await self.ensure_member(chat_id, from_user_id)
        await self.ensure_member(chat_id, to_user_id)
        if int(sender["balance"]) < amount:
            return False
        await self.conn.execute(
            "UPDATE chat_members SET balance = balance - ? WHERE chat_id = ? AND user_id = ? AND balance >= ?",
            (amount, chat_id, from_user_id, amount),
        )
        cur = await self.conn.execute("SELECT changes()")
        changed = (await cur.fetchone())[0]
        if not changed:
            await self.conn.rollback()
            return False
        await self.conn.execute(
            "UPDATE chat_members SET balance = balance + ? WHERE chat_id = ? AND user_id = ?",
            (amount, chat_id, to_user_id),
        )
        await self.conn.commit()
        return True

    async def add_reputation(
        self, chat_id: int, target_user_id: int, giver_user_id: int, delta: int = 1, now_ts: int | None = None
    ) -> int:
        now = now_ts or int(time.time())
        target = await self.ensure_member(chat_id, target_user_id)
        await self.ensure_member(chat_id, giver_user_id)
        new_rep = int(target["reputation"]) + int(delta)
        await self.conn.execute(
            "UPDATE chat_members SET reputation = ? WHERE chat_id = ? AND user_id = ?",
            (new_rep, chat_id, target_user_id),
        )
        await self.conn.execute(
            "UPDATE chat_members SET last_rep_given_at = ? WHERE chat_id = ? AND user_id = ?",
            (now, chat_id, giver_user_id),
        )
        await self.conn.commit()
        return new_rep

    async def get_top_members(
        self, chat_id: int, order_by: str = "xp", limit: int = 10
    ) -> list[dict[str, Any]]:
        order_sql = _ALLOWED_TOP_ORDERS.get(order_by, _ALLOWED_TOP_ORDERS["xp"])
        today_key = datetime.now(MSK_TZ).strftime("%Y-%m-%d")
        extra_where = ""
        params: list[Any] = [chat_id]
        if order_by == "messages_today":
            extra_where = "AND cm.messages_day_key = ?"
            params.append(today_key)
        params.append(limit)
        cur = await self.conn.execute(
            f"""
            SELECT cm.*, u.username, u.username_display, u.full_name
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ? {extra_where}
            ORDER BY {order_sql}
            LIMIT ?
            """,
            params,
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_random_active_member(
        self, chat_id: int, exclude_user_id: int | None = None
    ) -> dict[str, Any] | None:
        if exclude_user_id is not None:
            cur = await self.conn.execute(
                """
                SELECT cm.*, u.username, u.full_name
                FROM chat_members cm
                LEFT JOIN users u ON u.user_id = cm.user_id
                WHERE cm.chat_id = ? AND cm.user_id != ?
                ORDER BY RANDOM()
                LIMIT 1
                """,
                (chat_id, exclude_user_id),
            )
        else:
            cur = await self.conn.execute(
                """
                SELECT cm.*, u.username, u.full_name
                FROM chat_members cm
                LEFT JOIN users u ON u.user_id = cm.user_id
                WHERE cm.chat_id = ?
                ORDER BY RANDOM()
                LIMIT 1
                """,
                (chat_id,),
            )
        row = await cur.fetchone()
        return dict(row) if row else None

    # ==========================================================================
    # Ранги (ranks)
    # ==========================================================================
    async def seed_default_ranks(self, chat_id: int) -> None:
        for r in DEFAULT_RANKS:
            await self.conn.execute(
                """
                INSERT OR IGNORE INTO ranks (
                    chat_id, level, name, emoji,
                    can_delete, can_mute, can_warn, can_kick, can_ban,
                    can_set_welcome, can_set_rules, can_manage_ranks, can_pin, can_notes,
                    can_call_all, can_manage_quotes, can_analytics
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chat_id,
                    r["level"],
                    r["name"],
                    r["emoji"],
                    r["can_delete"],
                    r["can_mute"],
                    r["can_warn"],
                    r["can_kick"],
                    r["can_ban"],
                    r["can_set_welcome"],
                    r["can_set_rules"],
                    r["can_manage_ranks"],
                    r["can_pin"],
                    r["can_notes"],
                    r.get("can_call_all", 0),
                    r.get("can_manage_quotes", 0),
                    r.get("can_analytics", 0),
                ),
            )

    async def get_ranks(self, chat_id: int, ascending: bool = False) -> list[dict[str, Any]]:
        order = "ASC" if ascending else "DESC"
        cur = await self.conn.execute(
            f"SELECT * FROM ranks WHERE chat_id = ? ORDER BY level {order}",
            (chat_id,),
        )
        rows = [dict(r) for r in await cur.fetchall()]
        if not rows:
            await self.seed_default_ranks(chat_id)
            await self.conn.commit()
            cur = await self.conn.execute(
                f"SELECT * FROM ranks WHERE chat_id = ? ORDER BY level {order}",
                (chat_id,),
            )
            rows = [dict(r) for r in await cur.fetchall()]
        return rows

    async def get_rank(self, chat_id: int, level: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM ranks WHERE chat_id = ? AND level = ?",
            (chat_id, level),
        )
        row = await cur.fetchone()
        if row is None:
            # Убеждаемся, что стандартные ранги засеяны
            await self.seed_default_ranks(chat_id)
            await self.conn.commit()
            cur = await self.conn.execute(
                "SELECT * FROM ranks WHERE chat_id = ? AND level = ?",
                (chat_id, level),
            )
            row = await cur.fetchone()
        return dict(row) if row else None

    async def upsert_rank(
        self,
        chat_id: int,
        level: int,
        name: str,
        emoji: str = "⭐️",
        permissions: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        if level <= MEMBER_RANK_LEVEL or level >= CREATOR_RANK_LEVEL:
            raise ValueError("Уровень кастомного ранга должен быть от 1 до 99.")
        perms = {k: int((permissions or {}).get(k, 0)) for k in PERMISSION_KEYS}
        await self.conn.execute(
            """
            INSERT INTO ranks (
                chat_id, level, name, emoji,
                can_delete, can_mute, can_warn, can_kick, can_ban,
                can_set_welcome, can_set_rules, can_manage_ranks, can_pin, can_notes,
                can_call_all, can_manage_quotes, can_analytics
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, level) DO UPDATE SET
                name = excluded.name,
                emoji = excluded.emoji
            """,
            (
                chat_id,
                level,
                name.strip(),
                emoji.strip() or "⭐️",
                perms["can_delete"],
                perms["can_mute"],
                perms["can_warn"],
                perms["can_kick"],
                perms["can_ban"],
                perms["can_set_welcome"],
                perms["can_set_rules"],
                perms["can_manage_ranks"],
                perms["can_pin"],
                perms["can_notes"],
                perms["can_call_all"],
                perms["can_manage_quotes"],
                perms["can_analytics"],
            ),
        )
        await self.conn.commit()
        return (await self.get_rank(chat_id, level)) or {}

    async def rename_rank(
        self, chat_id: int, level: int, new_name: str, new_emoji: str | None = None
    ) -> bool:
        rank = await self.get_rank(chat_id, level)
        if not rank:
            return False
        if new_emoji is not None:
            await self.conn.execute(
                "UPDATE ranks SET name = ?, emoji = ? WHERE chat_id = ? AND level = ?",
                (new_name.strip(), new_emoji.strip() or rank["emoji"], chat_id, level),
            )
        else:
            await self.conn.execute(
                "UPDATE ranks SET name = ? WHERE chat_id = ? AND level = ?",
                (new_name.strip(), chat_id, level),
            )
        await self.conn.commit()
        return True

    async def update_rank_emoji(self, chat_id: int, level: int, emoji: str) -> bool:
        """Обновить значок (смайлик) ЛЮБОГО ранга, включая Создателя (100) и Участника (0)."""
        rank = await self.get_rank(chat_id, level)
        if not rank:
            return False
        clean_emoji = emoji.strip()[:16]
        if not clean_emoji:
            return False
        await self.conn.execute(
            "UPDATE ranks SET emoji = ? WHERE chat_id = ? AND level = ?",
            (clean_emoji, chat_id, level),
        )
        await self.conn.commit()
        return True

    async def toggle_rank_permission(self, chat_id: int, level: int, perm_key: str) -> bool | None:
        if perm_key not in PERMISSION_KEYS or level in (MEMBER_RANK_LEVEL, CREATOR_RANK_LEVEL):
            return None
        rank = await self.get_rank(chat_id, level)
        if not rank:
            return None
        new_val = 0 if rank[perm_key] else 1
        await self.conn.execute(
            f"UPDATE ranks SET {perm_key} = ? WHERE chat_id = ? AND level = ?",
            (new_val, chat_id, level),
        )
        await self.conn.commit()
        return bool(new_val)

    async def delete_rank(self, chat_id: int, level: int) -> bool:
        if level in (MEMBER_RANK_LEVEL, CREATOR_RANK_LEVEL):
            return False
        rank = await self.get_rank(chat_id, level)
        if not rank:
            return False
        # Находим ближайший меньший ранг для участников с удаляемым рангом
        cur = await self.conn.execute(
            "SELECT MAX(level) FROM ranks WHERE chat_id = ? AND level < ?",
            (chat_id, level),
        )
        fallback_row = await cur.fetchone()
        fallback_level = int(fallback_row[0]) if (fallback_row and fallback_row[0] is not None) else 0
        await self.conn.execute(
            "UPDATE chat_members SET rank_level = ? WHERE chat_id = ? AND rank_level = ?",
            (fallback_level, chat_id, level),
        )
        await self.conn.execute(
            "DELETE FROM ranks WHERE chat_id = ? AND level = ?",
            (chat_id, level),
        )
        await self.conn.commit()
        return True

    async def get_staff_members(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.user_id, cm.rank_level, u.username_display, u.full_name,
                   r.name AS rank_name, r.emoji AS rank_emoji
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            LEFT JOIN ranks r ON r.chat_id = cm.chat_id AND r.level = cm.rank_level
            WHERE cm.chat_id = ? AND cm.rank_level > 0 AND cm.rank_level < ?
            ORDER BY cm.rank_level DESC, cm.user_id ASC
            """,
            (chat_id, CREATOR_RANK_LEVEL),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Наказания (punishments)
    # ==========================================================================
    async def add_punishment(
        self,
        chat_id: int,
        user_id: int,
        moderator_id: int,
        action: str,
        reason: str = "",
        duration_seconds: int | None = None,
        expires_at: int | None = None,
        is_active: int = 1,
    ) -> int:
        now = int(time.time())
        if action in ("ban", "mute") and is_active:
            # Деактивируем старое активное наказание того же типа
            await self.conn.execute(
                "UPDATE punishments SET is_active = 0 WHERE chat_id = ? AND user_id = ? AND action = ? AND is_active = 1",
                (chat_id, user_id, action),
            )
        cur = await self.conn.execute(
            """
            INSERT INTO punishments (
                chat_id, user_id, moderator_id, action, reason,
                duration_seconds, expires_at, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (chat_id, user_id, moderator_id, action, reason, duration_seconds, expires_at, is_active, now),
        )
        await self.conn.commit()
        return int(cur.lastrowid)

    async def deactivate_punishments(self, chat_id: int, user_id: int, action: str) -> None:
        await self.conn.execute(
            "UPDATE punishments SET is_active = 0 WHERE chat_id = ? AND user_id = ? AND action = ? AND is_active = 1",
            (chat_id, user_id, action),
        )
        await self.conn.commit()

    async def get_active_punishments(
        self, chat_id: int, action: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT p.*, u.full_name AS user_name, u.username_display AS user_username,
                   m.full_name AS mod_name
            FROM punishments p
            LEFT JOIN users u ON u.user_id = p.user_id
            LEFT JOIN users m ON m.user_id = p.moderator_id
            WHERE p.chat_id = ? AND p.action = ? AND p.is_active = 1
            ORDER BY p.created_at DESC
            LIMIT ?
            """,
            (chat_id, action, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_expired_punishments(self, now_ts: int | None = None) -> list[dict[str, Any]]:
        now = now_ts or int(time.time())
        cur = await self.conn.execute(
            """
            SELECT * FROM punishments
            WHERE is_active = 1 AND expires_at IS NOT NULL AND expires_at <= ?
            """,
            (now,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def mark_punishment_inactive(self, punishment_id: int) -> None:
        await self.conn.execute(
            "UPDATE punishments SET is_active = 0 WHERE id = ?",
            (punishment_id,),
        )
        await self.conn.commit()

    async def get_user_punishment_history(
        self, chat_id: int, user_id: int, limit: int = 15
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT p.*, m.full_name AS mod_name
            FROM punishments p
            LEFT JOIN users m ON m.user_id = p.moderator_id
            WHERE p.chat_id = ? AND p.user_id = ?
            ORDER BY p.created_at DESC
            LIMIT ?
            """,
            (chat_id, user_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Браки (marriages)
    # ==========================================================================
    async def get_marriage(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            """
            SELECT m.*,
                   u1.full_name AS user1_name, u1.username_display AS user1_username,
                   u2.full_name AS user2_name, u2.username_display AS user2_username
            FROM marriages m
            LEFT JOIN users u1 ON u1.user_id = m.user1_id
            LEFT JOIN users u2 ON u2.user_id = m.user2_id
            WHERE m.chat_id = ? AND (m.user1_id = ? OR m.user2_id = ?)
            LIMIT 1
            """,
            (chat_id, user_id, user_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def create_marriage(
        self, chat_id: int, user_a: int, user_b: int, married_at: int | None = None
    ) -> dict[str, Any] | None:
        if user_a == user_b:
            return None
        if await self.get_marriage(chat_id, user_a) or await self.get_marriage(chat_id, user_b):
            return None
        u1, u2 = (user_a, user_b) if user_a < user_b else (user_b, user_a)
        ts = married_at or int(time.time())
        try:
            await self.conn.execute(
                "INSERT INTO marriages (chat_id, user1_id, user2_id, married_at) VALUES (?, ?, ?, ?)",
                (chat_id, u1, u2, ts),
            )
            await self.conn.commit()
        except aiosqlite.IntegrityError:
            return None
        return await self.get_marriage(chat_id, u1)

    async def delete_marriage(self, chat_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM marriages WHERE chat_id = ? AND (user1_id = ? OR user2_id = ?)",
            (chat_id, user_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def update_marriage_date(self, chat_id: int, user_id: int, new_married_at: int) -> bool:
        cur = await self.conn.execute(
            "UPDATE marriages SET married_at = ? WHERE chat_id = ? AND (user1_id = ? OR user2_id = ?)",
            (int(new_married_at), chat_id, user_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_marriages(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT m.*,
                   u1.full_name AS user1_name, u1.username_display AS user1_username,
                   u2.full_name AS user2_name, u2.username_display AS user2_username
            FROM marriages m
            LEFT JOIN users u1 ON u1.user_id = m.user1_id
            LEFT JOIN users u2 ON u2.user_id = m.user2_id
            WHERE m.chat_id = ?
            ORDER BY m.married_at ASC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Питомцы (pets)
    # ==========================================================================
    async def get_pet(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM pets WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def create_or_replace_pet(
        self, chat_id: int, user_id: int, species_id: str, nickname: str, level: int = 1
    ) -> dict[str, Any]:
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO pets (chat_id, user_id, species_id, nickname, level, xp, satiety, created_at)
            VALUES (?, ?, ?, ?, ?, 0, 100, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                species_id = excluded.species_id,
                nickname = excluded.nickname,
                level = excluded.level,
                xp = 0,
                satiety = 100,
                last_fed_at = 0,
                last_walk_at = 0,
                created_at = excluded.created_at
            """,
            (chat_id, user_id, species_id, nickname.strip(), max(1, int(level)), now),
        )
        await self.conn.commit()
        return (await self.get_pet(chat_id, user_id)) or {}

    async def update_pet(self, chat_id: int, user_id: int, **kwargs: Any) -> None:
        valid = {k: v for k, v in kwargs.items() if k in _ALLOWED_PET_FIELDS}
        if not valid:
            return
        clauses = ", ".join(f"{col} = ?" for col in valid)
        values = list(valid.values()) + [chat_id, user_id]
        await self.conn.execute(
            f"UPDATE pets SET {clauses} WHERE chat_id = ? AND user_id = ?",
            values,
        )
        await self.conn.commit()

    async def delete_pet(self, chat_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM pets WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_top_pets(self, chat_id: int, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT p.*, u.full_name AS owner_name
            FROM pets p
            LEFT JOIN users u ON u.user_id = p.user_id
            WHERE p.chat_id = ?
            ORDER BY p.level DESC, p.xp DESC, p.created_at ASC
            LIMIT ?
            """,
            (chat_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Игровые серверы CS 1.6 (game_servers)
    # ==========================================================================
    async def add_server(
        self, chat_id: int, host: str, port: int, custom_name: str, added_by: int
    ) -> tuple[dict[str, Any], bool]:
        now = int(time.time())
        clean_host = host.strip().lower()
        cur = await self.conn.execute(
            "SELECT * FROM game_servers WHERE chat_id = ? AND host = ? AND port = ?",
            (chat_id, clean_host, port),
        )
        existing = await cur.fetchone()
        if existing is not None:
            if custom_name.strip():
                await self.conn.execute(
                    "UPDATE game_servers SET custom_name = ? WHERE id = ?",
                    (custom_name.strip(), existing["id"]),
                )
                await self.conn.commit()
                cur = await self.conn.execute(
                    "SELECT * FROM game_servers WHERE id = ?", (existing["id"],)
                )
                existing = await cur.fetchone()
            return dict(existing), False

        cur_pos = await self.conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM game_servers WHERE chat_id = ?",
            (chat_id,),
        )
        pos = int((await cur_pos.fetchone())[0])
        cur_ins = await self.conn.execute(
            """
            INSERT INTO game_servers (chat_id, host, port, custom_name, position, added_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (chat_id, clean_host, int(port), custom_name.strip(), pos, added_by, now),
        )
        await self.conn.commit()
        cur_new = await self.conn.execute(
            "SELECT * FROM game_servers WHERE id = ?", (cur_ins.lastrowid,)
        )
        return dict(await cur_new.fetchone()), True

    async def list_servers(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM game_servers WHERE chat_id = ? ORDER BY position ASC, id ASC",
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_server(self, chat_id: int, server_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM game_servers WHERE chat_id = ? AND id = ?",
            (chat_id, server_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_server_by_query(self, chat_id: int, query: str) -> dict[str, Any] | None:
        servers = await self.list_servers(chat_id)
        if not servers:
            return None
        q = query.strip().lower()
        if q.isdigit():
            idx = int(q)
            if 1 <= idx <= len(servers):
                return servers[idx - 1]
            for s in servers:
                if s["id"] == idx:
                    return s
        for s in servers:
            addr = f"{s['host']}:{s['port']}"
            if q in (addr, s["host"], s["custom_name"].lower()):
                return s
        return None

    async def update_server_name(self, chat_id: int, server_id: int, custom_name: str) -> bool:
        cur = await self.conn.execute(
            "UPDATE game_servers SET custom_name = ? WHERE chat_id = ? AND id = ?",
            (custom_name.strip(), chat_id, server_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def remove_server(self, chat_id: int, server_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM game_servers WHERE chat_id = ? AND id = ?",
            (chat_id, server_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # ==========================================================================
    # Заметки (notes)
    # ==========================================================================
    async def upsert_note(self, chat_id: int, name: str, content: str, created_by: int) -> None:
        now = int(time.time())
        clean_name = name.strip().lower().lstrip("!")
        await self.conn.execute(
            """
            INSERT INTO notes (chat_id, name, content, created_by, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, name) DO UPDATE SET
                content = excluded.content,
                created_by = excluded.created_by,
                updated_at = excluded.updated_at
            """,
            (chat_id, clean_name, content.strip(), created_by, now),
        )
        await self.conn.commit()

    async def get_note(self, chat_id: int, name: str) -> dict[str, Any] | None:
        clean_name = name.strip().lower().lstrip("!")
        cur = await self.conn.execute(
            "SELECT * FROM notes WHERE chat_id = ? AND name = ?",
            (chat_id, clean_name),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def list_notes(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM notes WHERE chat_id = ? ORDER BY name ASC",
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def delete_note(self, chat_id: int, name: str) -> bool:
        clean_name = name.strip().lower().lstrip("!")
        cur = await self.conn.execute(
            "DELETE FROM notes WHERE chat_id = ? AND name = ?",
            (chat_id, clean_name),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # ==========================================================================
    # Никнеймы участников беседы (+ник, -ник, !ник, !ники)
    # ==========================================================================
    async def set_nickname(self, chat_id: int, user_id: int, nickname: str | None) -> None:
        await self.ensure_member(chat_id, user_id)
        val = nickname.strip() if nickname and nickname.strip() else None
        await self.conn.execute(
            "UPDATE chat_members SET nickname = ? WHERE chat_id = ? AND user_id = ?",
            (val, chat_id, user_id),
        )
        await self.conn.commit()

    async def get_nickname(self, chat_id: int, user_id: int) -> str | None:
        cur = await self.conn.execute(
            "SELECT nickname FROM chat_members WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        if not row or not row["nickname"]:
            return None
        return str(row["nickname"])

    async def list_nicknames(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.user_id, cm.nickname, u.full_name, u.username_display
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ? AND cm.nickname IS NOT NULL AND TRIM(cm.nickname) != ''
            ORDER BY LOWER(cm.nickname) ASC, cm.user_id ASC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Брачная ночь и дети супругов (children)
    # ==========================================================================
    async def record_wedding_night(self, marriage_id: int, now_ts: int | None = None) -> int:
        now = now_ts or int(time.time())
        await self.conn.execute(
            """
            UPDATE marriages
            SET last_wedding_night_at = ?, wedding_nights_count = wedding_nights_count + 1
            WHERE id = ?
            """,
            (now, marriage_id),
        )
        await self.conn.commit()
        cur = await self.conn.execute(
            "SELECT wedding_nights_count FROM marriages WHERE id = ?", (marriage_id,)
        )
        row = await cur.fetchone()
        return int(row[0]) if row else 1

    async def get_child_by_marriage(self, marriage_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM children WHERE marriage_id = ?",
            (marriage_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_child_by_user(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        marriage = await self.get_marriage(chat_id, user_id)
        if not marriage:
            return None
        return await self.get_child_by_marriage(int(marriage["id"]))

    async def create_child(
        self, chat_id: int, marriage_id: int, name: str, gender: str
    ) -> dict[str, Any] | None:
        now = int(time.time())
        try:
            await self.conn.execute(
                """
                INSERT INTO children (
                    chat_id, marriage_id, name, gender, satiety, happiness,
                    last_fed_at, last_walk_at, last_decay_at, warned_low, born_at
                ) VALUES (?, ?, ?, ?, 100, 100, ?, ?, ?, 0, ?)
                """,
                (chat_id, marriage_id, name.strip(), gender, now, now, now, now),
            )
            await self.conn.commit()
        except aiosqlite.IntegrityError:
            return None
        return await self.get_child_by_marriage(marriage_id)

    async def update_child(self, child_id: int, **kwargs: Any) -> None:
        allowed = {
            "name",
            "satiety",
            "happiness",
            "last_fed_at",
            "last_walk_at",
            "last_decay_at",
            "warned_low",
        }
        valid = {k: v for k, v in kwargs.items() if k in allowed}
        if not valid:
            return
        clauses = ", ".join(f"{col} = ?" for col in valid)
        values = list(valid.values()) + [child_id]
        await self.conn.execute(f"UPDATE children SET {clauses} WHERE id = ?", values)
        await self.conn.commit()

    async def delete_child(self, child_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM children WHERE id = ?", (child_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_all_children_with_parents(self) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT c.*, m.user1_id, m.user2_id,
                   u1.full_name AS user1_name, u2.full_name AS user2_name
            FROM children c
            JOIN marriages m ON m.id = c.marriage_id
            LEFT JOIN users u1 ON u1.user_id = m.user1_id
            LEFT JOIN users u2 ON u2.user_id = m.user2_id
            """
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Предварительная выдача ролей Мафии (владелец через админ-панель)
    # ==========================================================================
    async def set_mafia_preset_role(
        self, chat_id: int, user_id: int, role_key: str, set_by: int
    ) -> None:
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO mafia_preset_roles (chat_id, user_id, role_key, set_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                role_key = excluded.role_key,
                set_by = excluded.set_by,
                created_at = excluded.created_at
            """,
            (chat_id, user_id, role_key, set_by, now),
        )
        await self.conn.commit()

    async def delete_mafia_preset_role(self, chat_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM mafia_preset_roles WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_mafia_preset_roles(self, chat_id: int) -> dict[int, str]:
        cur = await self.conn.execute(
            "SELECT user_id, role_key FROM mafia_preset_roles WHERE chat_id = ?",
            (chat_id,),
        )
        return {int(r["user_id"]): str(r["role_key"]) for r in await cur.fetchall()}

    async def list_mafia_preset_roles_detailed(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT mp.*, u.full_name, u.username_display
            FROM mafia_preset_roles mp
            LEFT JOIN users u ON u.user_id = mp.user_id
            WHERE mp.chat_id = ?
            ORDER BY mp.created_at DESC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def clear_mafia_preset_roles_for_users(self, chat_id: int, user_ids: list[int]) -> None:
        if not user_ids:
            return
        placeholders = ",".join("?" for _ in user_ids)
        await self.conn.execute(
            f"DELETE FROM mafia_preset_roles WHERE chat_id = ? AND user_id IN ({placeholders})",
            [chat_id, *user_ids],
        )
        await self.conn.commit()

    # ==========================================================================
    # Кланы (создание, казна без вывода, прокачка, иерархия, анти-дюп)
    # ==========================================================================
    async def get_user_clan(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            """
            SELECT c.*, cm.role AS my_role, cm.donated AS my_donated, cm.joined_at AS my_joined_at
            FROM clan_members cm
            JOIN clans c ON c.id = cm.clan_id
            WHERE cm.chat_id = ? AND cm.user_id = ?
            """,
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_clan_by_id(self, clan_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM clans WHERE id = ?", (clan_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_clan_members(self, clan_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.*, u.full_name, u.username_display
            FROM clan_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.clan_id = ?
            ORDER BY
                CASE cm.role WHEN 'leader' THEN 3 WHEN 'officer' THEN 2 ELSE 1 END DESC,
                cm.donated DESC,
                cm.joined_at ASC
            """,
            (clan_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def count_clan_members(self, clan_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM clan_members WHERE clan_id = ?", (clan_id,)
        )
        row = await cur.fetchone()
        return int(row["cnt"]) if row else 0

    async def create_clan_atomic(
        self, chat_id: int, leader_id: int, name: str, tag: str, cost: int
    ) -> tuple[dict[str, Any] | None, str | None]:
        """
        Атомарно создать клан: проверяет отсутствие членства, уникальность имени
        и списывает стоимость одной SQL-транзакцией (защита от дюпа/двойного списания).
        """
        await self.ensure_member(chat_id, leader_id)
        if await self.get_user_clan(chat_id, leader_id):
            return None, "already_in_clan"

        clean_name = name.strip()
        name_lower = clean_name.lower()
        cur_dup = await self.conn.execute(
            "SELECT 1 FROM clans WHERE chat_id = ? AND name_lower = ?",
            (chat_id, name_lower),
        )
        if await cur_dup.fetchone():
            return None, "name_taken"

        now = int(time.time())
        try:
            cur_pay = await self.conn.execute(
                """
                UPDATE chat_members
                SET balance = balance - ?
                WHERE chat_id = ? AND user_id = ? AND balance >= ?
                """,
                (cost, chat_id, leader_id, cost),
            )
            if cur_pay.rowcount != 1:
                await self.conn.rollback()
                return None, "insufficient_funds"

            cur_ins = await self.conn.execute(
                """
                INSERT INTO clans (chat_id, name, name_lower, tag, leader_id, level, treasury, total_donated, created_at)
                VALUES (?, ?, ?, ?, ?, 1, 0, 0, ?)
                """,
                (chat_id, clean_name, name_lower, tag.strip(), leader_id, now),
            )
            clan_id = int(cur_ins.lastrowid)
            await self.conn.execute(
                """
                INSERT INTO clan_members (chat_id, clan_id, user_id, role, donated, joined_at)
                VALUES (?, ?, ?, 'leader', 0, ?)
                """,
                (chat_id, clan_id, leader_id, now),
            )
            await self.conn.commit()
        except aiosqlite.IntegrityError:
            await self.conn.rollback()
            return None, "conflict"

        return await self.get_user_clan(chat_id, leader_id), None

    async def add_clan_member(self, chat_id: int, clan_id: int, user_id: int) -> bool:
        await self.ensure_member(chat_id, user_id)
        now = int(time.time())
        try:
            await self.conn.execute(
                """
                INSERT INTO clan_members (chat_id, clan_id, user_id, role, donated, joined_at)
                VALUES (?, ?, ?, 'member', 0, ?)
                """,
                (chat_id, clan_id, user_id, now),
            )
            await self.conn.commit()
            return True
        except aiosqlite.IntegrityError:
            await self.conn.rollback()
            return False

    async def remove_clan_member(self, chat_id: int, clan_id: int, user_id: int) -> bool:
        now = int(time.time())
        cur = await self.conn.execute(
            "DELETE FROM clan_members WHERE chat_id = ? AND clan_id = ? AND user_id = ?",
            (chat_id, clan_id, user_id),
        )
        if cur.rowcount > 0:
            await self.conn.execute(
                "UPDATE chat_members SET last_clan_left_at = ? WHERE chat_id = ? AND user_id = ?",
                (now, chat_id, user_id),
            )
            await self.conn.commit()
            return True
        return False

    async def set_clan_member_role(
        self, chat_id: int, clan_id: int, user_id: int, role: str
    ) -> bool:
        cur = await self.conn.execute(
            "UPDATE clan_members SET role = ? WHERE chat_id = ? AND clan_id = ? AND user_id = ?",
            (role, chat_id, clan_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def transfer_clan_leadership(
        self, chat_id: int, clan_id: int, old_leader_id: int, new_leader_id: int
    ) -> bool:
        cur_check = await self.conn.execute(
            "SELECT 1 FROM clan_members WHERE chat_id = ? AND clan_id = ? AND user_id = ?",
            (chat_id, clan_id, new_leader_id),
        )
        if not await cur_check.fetchone():
            return False
        await self.conn.execute(
            "UPDATE clan_members SET role = 'officer' WHERE chat_id = ? AND clan_id = ? AND user_id = ?",
            (chat_id, clan_id, old_leader_id),
        )
        await self.conn.execute(
            "UPDATE clan_members SET role = 'leader' WHERE chat_id = ? AND clan_id = ? AND user_id = ?",
            (chat_id, clan_id, new_leader_id),
        )
        await self.conn.execute(
            "UPDATE clans SET leader_id = ? WHERE id = ?",
            (new_leader_id, clan_id),
        )
        await self.conn.commit()
        return True

    async def disband_clan(self, chat_id: int, clan_id: int) -> bool:
        """Распустить клан (казна сгорает — анти-дюп, всем участникам ставится КД 24ч)."""
        now = int(time.time())
        members = await self.get_clan_members(clan_id)
        cur = await self.conn.execute(
            "DELETE FROM clans WHERE id = ? AND chat_id = ?", (clan_id, chat_id)
        )
        if cur.rowcount > 0:
            for m in members:
                await self.conn.execute(
                    "UPDATE chat_members SET last_clan_left_at = ? WHERE chat_id = ? AND user_id = ?",
                    (now, chat_id, int(m["user_id"])),
                )
            await self.conn.commit()
            return True
        return False

    async def deposit_clan_treasury_atomic(
        self, chat_id: int, clan_id: int, user_id: int, amount: int
    ) -> tuple[bool, int]:
        """Атомарный взнос в казну клана (БЕЗ возможности обратного вывода — анти-дюп!)."""
        if amount <= 0:
            return False, 0
        await self.ensure_member(chat_id, user_id)
        cur_pay = await self.conn.execute(
            """
            UPDATE chat_members
            SET balance = balance - ?
            WHERE chat_id = ? AND user_id = ? AND balance >= ?
            """,
            (amount, chat_id, user_id, amount),
        )
        if cur_pay.rowcount != 1:
            await self.conn.rollback()
            return False, 0

        cur_cm = await self.conn.execute(
            """
            UPDATE clan_members
            SET donated = donated + ?
            WHERE chat_id = ? AND clan_id = ? AND user_id = ?
            """,
            (amount, chat_id, clan_id, user_id),
        )
        if cur_cm.rowcount != 1:
            await self.conn.rollback()
            return False, 0

        await self.conn.execute(
            """
            UPDATE clans
            SET treasury = treasury + ?, total_donated = total_donated + ?
            WHERE id = ?
            """,
            (amount, amount, clan_id),
        )
        await self.conn.commit()
        clan = await self.get_clan_by_id(clan_id)
        return True, int(clan["treasury"]) if clan else 0

    async def upgrade_clan_atomic(
        self, clan_id: int, expected_level: int, cost: int
    ) -> bool:
        """Атомарно улучшить уровень клана за счёт казны (защита от двойного клика)."""
        cur = await self.conn.execute(
            """
            UPDATE clans
            SET level = level + 1, treasury = treasury - ?
            WHERE id = ? AND level = ? AND treasury >= ?
            """,
            (cost, clan_id, expected_level, cost),
        )
        await self.conn.commit()
        return cur.rowcount == 1

    async def update_clan_meta(
        self, clan_id: int, *, tag: str | None = None, description: str | None = None
    ) -> None:
        if tag is not None:
            await self.conn.execute("UPDATE clans SET tag = ? WHERE id = ?", (tag[:8], clan_id))
        if description is not None:
            await self.conn.execute(
                "UPDATE clans SET description = ? WHERE id = ?", (description[:200], clan_id)
            )
        await self.conn.commit()

    async def get_top_clans(self, chat_id: int, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT c.*, u.full_name AS leader_name,
                   (SELECT COUNT(*) FROM clan_members cm WHERE cm.clan_id = c.id) AS members_count
            FROM clans c
            LEFT JOIN users u ON u.user_id = c.leader_id
            WHERE c.chat_id = ?
            ORDER BY c.level DESC, c.total_donated DESC, c.treasury DESC
            LIMIT ?
            """,
            (chat_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Подарки (сохраняются в профиле !кто я с указанием названия и дарителя)
    # ==========================================================================
    async def buy_gift_atomic(
        self,
        chat_id: int,
        sender_id: int,
        sender_name: str,
        recipient_id: int,
        gift_id: str,
        price: int,
    ) -> tuple[bool, int]:
        """Атомарно купить подарок за SV и закрепить его в профиле получателя."""
        await self.ensure_member(chat_id, sender_id)
        await self.ensure_member(chat_id, recipient_id)
        cur_pay = await self.conn.execute(
            """
            UPDATE chat_members
            SET balance = balance - ?
            WHERE chat_id = ? AND user_id = ? AND balance >= ?
            """,
            (price, chat_id, sender_id, price),
        )
        if cur_pay.rowcount != 1:
            await self.conn.rollback()
            m = await self.ensure_member(chat_id, sender_id)
            return False, int(m["balance"])

        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO user_gifts (chat_id, recipient_id, sender_id, sender_name, gift_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (chat_id, recipient_id, sender_id, sender_name.strip(), gift_id, now),
        )
        await self.conn.commit()
        m = await self.ensure_member(chat_id, sender_id)
        return True, int(m["balance"])

    async def get_user_gifts(
        self, chat_id: int, recipient_id: int, limit: int = 50
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT g.*, COALESCE(NULLIF(u.full_name, ''), g.sender_name) AS giver_name
            FROM user_gifts g
            LEFT JOIN users u ON u.user_id = g.sender_id
            WHERE g.chat_id = ? AND g.recipient_id = ?
            ORDER BY g.created_at DESC, g.id DESC
            LIMIT ?
            """,
            (chat_id, recipient_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def count_user_gifts(self, chat_id: int, recipient_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM user_gifts WHERE chat_id = ? AND recipient_id = ?",
            (chat_id, recipient_id),
        )
        row = await cur.fetchone()
        return int(row["cnt"]) if row else 0

    # ==========================================================================
    # Виртуальные бизнесы (покупка, прокачка, сбор дохода, топ, анти-дюп)
    # ==========================================================================
    async def get_business(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM businesses WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def buy_business_atomic(
        self, chat_id: int, user_id: int, biz_id: str, price: int, now_ts: int | None = None
    ) -> tuple[dict[str, Any] | None, str | None]:
        """
        Атомарно купить бизнес (1 на игрока в беседе).
        last_collect_at сразу ставится в now_ts — нельзя купить и мгновенно собрать доход!
        """
        await self.ensure_member(chat_id, user_id)
        if await self.get_business(chat_id, user_id):
            return None, "already_has_business"

        now = now_ts if now_ts is not None else int(time.time())
        try:
            cur_pay = await self.conn.execute(
                """
                UPDATE chat_members
                SET balance = balance - ?
                WHERE chat_id = ? AND user_id = ? AND balance >= ?
                """,
                (price, chat_id, user_id, price),
            )
            if cur_pay.rowcount != 1:
                await self.conn.rollback()
                return None, "insufficient_funds"

            await self.conn.execute(
                """
                INSERT INTO businesses (chat_id, user_id, biz_id, custom_name, level, last_collect_at, total_earned, created_at)
                VALUES (?, ?, ?, '', 1, ?, 0, ?)
                """,
                (chat_id, user_id, biz_id, now, now),
            )
            await self.conn.commit()
        except aiosqlite.IntegrityError:
            await self.conn.rollback()
            return None, "already_has_business"

        return await self.get_business(chat_id, user_id), None

    async def upgrade_business_atomic(
        self, chat_id: int, user_id: int, expected_level: int, cost: int
    ) -> tuple[bool, str | None]:
        """Атомарная прокачка бизнеса с защитой от двойного нажатия."""
        cur_pay = await self.conn.execute(
            """
            UPDATE chat_members
            SET balance = balance - ?
            WHERE chat_id = ? AND user_id = ? AND balance >= ?
            """,
            (cost, chat_id, user_id, cost),
        )
        if cur_pay.rowcount != 1:
            await self.conn.rollback()
            return False, "insufficient_funds"

        cur_up = await self.conn.execute(
            """
            UPDATE businesses
            SET level = level + 1
            WHERE chat_id = ? AND user_id = ? AND level = ?
            """,
            (chat_id, user_id, expected_level),
        )
        if cur_up.rowcount != 1:
            await self.conn.rollback()
            return False, "conflict"

        await self.conn.commit()
        return True, None

    async def collect_business_atomic(
        self,
        chat_id: int,
        user_id: int,
        expected_last_collect_at: int,
        now_ts: int,
        net_income: int,
    ) -> tuple[bool, int]:
        """
        Compare-and-swap сбор дохода бизнеса: два одновременных клика
        НИКОГДА не начислят доход дважды!
        """
        cur_upd = await self.conn.execute(
            """
            UPDATE businesses
            SET last_collect_at = ?, total_earned = total_earned + ?
            WHERE chat_id = ? AND user_id = ? AND last_collect_at = ?
            """,
            (now_ts, net_income, chat_id, user_id, expected_last_collect_at),
        )
        if cur_upd.rowcount != 1:
            await self.conn.rollback()
            return False, 0

        await self.conn.execute(
            "UPDATE chat_members SET balance = balance + ? WHERE chat_id = ? AND user_id = ?",
            (net_income, chat_id, user_id),
        )
        await self.conn.commit()
        m = await self.ensure_member(chat_id, user_id)
        return True, int(m["balance"])

    async def sell_business_atomic(
        self, chat_id: int, user_id: int, refund_amount: int, now_ts: int | None = None
    ) -> tuple[bool, int]:
        """Атомарная продажа бизнеса (50% базовой цены, защита от двойной продажи!)."""
        now = now_ts if now_ts is not None else int(time.time())
        cur_del = await self.conn.execute(
            "DELETE FROM businesses WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        if cur_del.rowcount != 1:
            await self.conn.rollback()
            return False, 0

        await self.conn.execute(
            """
            UPDATE chat_members
            SET balance = balance + ?, last_business_sold_at = ?
            WHERE chat_id = ? AND user_id = ?
            """,
            (refund_amount, now, chat_id, user_id),
        )
        await self.conn.commit()
        m = await self.ensure_member(chat_id, user_id)
        return True, int(m["balance"])

    async def rename_business(self, chat_id: int, user_id: int, custom_name: str) -> bool:
        cur = await self.conn.execute(
            "UPDATE businesses SET custom_name = ? WHERE chat_id = ? AND user_id = ?",
            (custom_name.strip()[:36], chat_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_top_businesses(self, chat_id: int, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT b.*, u.full_name AS owner_name, u.username_display
            FROM businesses b
            LEFT JOIN users u ON u.user_id = b.user_id
            WHERE b.chat_id = ?
            """,
            (chat_id,),
        )
        rows = [dict(r) for r in await cur.fetchall()]
        # Сортируем по реальному чистому доходу (и уровню + суммарному заработку)
        from utils.constants import BUSINESS_CATALOG, calc_business_net_income

        def _sort_key(row: dict[str, Any]) -> tuple[int, int, int]:
            btype = BUSINESS_CATALOG.get(row["biz_id"])
            base_inc = btype.base_income if btype else 0
            _, _, net = calc_business_net_income(base_inc, int(row["level"]))
            return (net, int(row["level"]), int(row["total_earned"]))

        rows.sort(key=_sort_key, reverse=True)
        return rows[:limit]

    # ==========================================================================
    # Предварительная выдача ролей в игре «Суд SchoolVips»
    # ==========================================================================
    async def set_court_preset_role(
        self, chat_id: int, user_id: int, role_key: str, set_by: int
    ) -> None:
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO court_preset_roles (chat_id, user_id, role_key, set_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                role_key = excluded.role_key,
                set_by = excluded.set_by,
                created_at = excluded.created_at
            """,
            (chat_id, user_id, role_key, set_by, now),
        )
        await self.conn.commit()

    async def delete_court_preset_role(self, chat_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM court_preset_roles WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_court_preset_roles(self, chat_id: int) -> dict[int, str]:
        cur = await self.conn.execute(
            "SELECT user_id, role_key FROM court_preset_roles WHERE chat_id = ?",
            (chat_id,),
        )
        return {int(r["user_id"]): str(r["role_key"]) for r in await cur.fetchall()}

    async def list_court_preset_roles_detailed(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cp.*, u.full_name, u.username_display
            FROM court_preset_roles cp
            LEFT JOIN users u ON u.user_id = cp.user_id
            WHERE cp.chat_id = ?
            ORDER BY cp.created_at DESC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def clear_court_preset_roles_for_users(self, chat_id: int, user_ids: list[int]) -> None:
        if not user_ids:
            return
        placeholders = ",".join("?" for _ in user_ids)
        await self.conn.execute(
            f"DELETE FROM court_preset_roles WHERE chat_id = ? AND user_id IN ({placeholders})",
            [chat_id, *user_ids],
        )
        await self.conn.commit()

    # ==========================================================================
    # Кейсы CS 1.6 и Инвентарь скинов (атомарное открытие и продажа — анти-дюп!)
    # ==========================================================================
    async def open_case_atomic(
        self, chat_id: int, user_id: int, price: int, skin_id: str
    ) -> tuple[int | None, int]:
        """Атомарно списать 250 SV и выдать выпавший скин в инвентарь. Возвращает (inv_item_id, balance)."""
        await self.ensure_member(chat_id, user_id)
        cur_pay = await self.conn.execute(
            """
            UPDATE chat_members
            SET balance = balance - ?
            WHERE chat_id = ? AND user_id = ? AND balance >= ?
            """,
            (price, chat_id, user_id, price),
        )
        if cur_pay.rowcount != 1:
            await self.conn.rollback()
            m = await self.ensure_member(chat_id, user_id)
            return None, int(m["balance"])

        now = int(time.time())
        cur_ins = await self.conn.execute(
            """
            INSERT INTO user_inventory (chat_id, user_id, skin_id, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (chat_id, user_id, skin_id, now),
        )
        item_id = int(cur_ins.lastrowid)
        await self.conn.commit()
        m = await self.ensure_member(chat_id, user_id)
        return item_id, int(m["balance"])

    async def get_user_inventory(
        self, chat_id: int, user_id: int
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT * FROM user_inventory
            WHERE chat_id = ? AND user_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (chat_id, user_id),
        )
        rows = [dict(r) for r in await cur.fetchall()]
        from utils.constants import CASE_SKINS_BY_ID, SKIN_RARITIES

        def _inv_key(r: dict[str, Any]) -> tuple[int, int, int]:
            sk = CASE_SKINS_BY_ID.get(r["skin_id"])
            if not sk:
                return (0, 0, int(r["id"]))
            r_order = SKIN_RARITIES.get(sk.rarity, ("", "", 0, 0.0))[2]
            return (r_order, sk.sell_price, int(r["id"]))

        rows.sort(key=_inv_key, reverse=True)
        return rows

    async def get_user_best_skin(self, chat_id: int, user_id: int) -> tuple[dict[str, Any] | None, int]:
        inv = await self.get_user_inventory(chat_id, user_id)
        return (inv[0] if inv else None), len(inv)

    async def sell_inventory_item_atomic(
        self, chat_id: int, user_id: int, item_id: int
    ) -> tuple[bool, str | None, int, int]:
        """Атомарно продать 1 скин по его ID. Возвращает (ok, skin_id, sell_price, new_balance)."""
        from utils.constants import CASE_SKINS_BY_ID

        cur_sel = await self.conn.execute(
            "SELECT skin_id FROM user_inventory WHERE id = ? AND chat_id = ? AND user_id = ?",
            (item_id, chat_id, user_id),
        )
        row = await cur_sel.fetchone()
        if not row:
            return False, None, 0, 0
        skin_id = str(row["skin_id"])
        skin = CASE_SKINS_BY_ID.get(skin_id)
        price = skin.sell_price if skin else 50

        cur_del = await self.conn.execute(
            "DELETE FROM user_inventory WHERE id = ? AND chat_id = ? AND user_id = ?",
            (item_id, chat_id, user_id),
        )
        if cur_del.rowcount != 1:
            await self.conn.rollback()
            return False, None, 0, 0

        await self.conn.execute(
            "UPDATE chat_members SET balance = balance + ? WHERE chat_id = ? AND user_id = ?",
            (price, chat_id, user_id),
        )
        await self.conn.commit()
        m = await self.ensure_member(chat_id, user_id)
        return True, skin_id, price, int(m["balance"])

    async def sell_inventory_by_rarities_atomic(
        self, chat_id: int, user_id: int, rarities: set[str]
    ) -> tuple[int, int, int]:
        """Атомарно продать все скины указанных редкостей. Возвращает (count, total_sv, new_balance)."""
        from utils.constants import CASE_SKINS_BY_ID

        inv = await self.get_user_inventory(chat_id, user_id)
        to_sell = [
            r for r in inv
            if (sk := CASE_SKINS_BY_ID.get(r["skin_id"])) is not None and sk.rarity in rarities
        ]
        if not to_sell:
            m = await self.ensure_member(chat_id, user_id)
            return 0, 0, int(m["balance"])

        ids = [int(r["id"]) for r in to_sell]
        placeholders = ",".join("?" for _ in ids)
        cur_del = await self.conn.execute(
            f"DELETE FROM user_inventory WHERE chat_id = ? AND user_id = ? AND id IN ({placeholders})",
            [chat_id, user_id, *ids],
        )
        deleted = cur_del.rowcount
        if deleted != len(ids):
            await self.conn.rollback()
            m = await self.ensure_member(chat_id, user_id)
            return 0, 0, int(m["balance"])

        total_sv = sum(CASE_SKINS_BY_ID[r["skin_id"]].sell_price for r in to_sell)
        await self.conn.execute(
            "UPDATE chat_members SET balance = balance + ? WHERE chat_id = ? AND user_id = ?",
            (total_sv, chat_id, user_id),
        )
        await self.conn.commit()
        m = await self.ensure_member(chat_id, user_id)
        return deleted, total_sv, int(m["balance"])

    # ==========================================================================
    # Стоп-слова автомодерации
    # ==========================================================================
    async def list_stopwords(self, chat_id: int) -> list[str]:
        cur = await self.conn.execute(
            "SELECT word FROM chat_stopwords WHERE chat_id = ? ORDER BY word ASC",
            (chat_id,),
        )
        return [str(r["word"]) for r in await cur.fetchall()]

    async def add_stopwords(self, chat_id: int, words: list[str], added_by: int) -> int:
        now = int(time.time())
        added = 0
        for raw in words:
            w = raw.strip().lower().replace("ё", "е")
            if not w or len(w) > 64:
                continue
            cur = await self.conn.execute(
                """
                INSERT OR IGNORE INTO chat_stopwords (chat_id, word, added_by, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (chat_id, w, added_by, now),
            )
            if cur.rowcount > 0:
                added += 1
        await self.conn.commit()
        return added

    async def remove_stopword(self, chat_id: int, word: str) -> bool:
        w = word.strip().lower().replace("ё", "е")
        cur = await self.conn.execute(
            "DELETE FROM chat_stopwords WHERE chat_id = ? AND word = ?",
            (chat_id, w),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def clear_stopwords(self, chat_id: int) -> int:
        cur = await self.conn.execute(
            "DELETE FROM chat_stopwords WHERE chat_id = ?", (chat_id,)
        )
        await self.conn.commit()
        return cur.rowcount

    # ==========================================================================
    # Получатели логов администрации в ЛС (admin_log_recipients)
    # ==========================================================================
    async def list_admin_log_recipients(self, chat_id: int) -> list[int]:
        cur = await self.conn.execute(
            "SELECT user_id FROM admin_log_recipients WHERE chat_id = ? ORDER BY added_at ASC",
            (chat_id,),
        )
        return [int(r["user_id"]) for r in await cur.fetchall()]

    async def list_admin_log_recipients_detailed(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT r.*, u.full_name, u.username_display, cm.nickname, cm.rank_level
            FROM admin_log_recipients r
            LEFT JOIN users u ON u.user_id = r.user_id
            LEFT JOIN chat_members cm ON cm.chat_id = r.chat_id AND cm.user_id = r.user_id
            WHERE r.chat_id = ?
            ORDER BY r.added_at ASC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def toggle_admin_log_recipient(self, chat_id: int, user_id: int) -> bool:
        """Переключить отправку логов в ЛС для выбранного админа. Возвращает True если включено."""
        cur = await self.conn.execute(
            "DELETE FROM admin_log_recipients WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        if cur.rowcount > 0:
            await self.conn.commit()
            return False
        await self.conn.execute(
            "INSERT INTO admin_log_recipients (chat_id, user_id, added_at) VALUES (?, ?, ?)",
            (chat_id, user_id, int(time.time())),
        )
        await self.conn.commit()
        return True

    async def add_admin_log_recipient(self, chat_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "INSERT OR IGNORE INTO admin_log_recipients (chat_id, user_id, added_at) VALUES (?, ?, ?)",
            (chat_id, user_id, int(time.time())),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_chat_staff_candidates(
        self, chat_id: int, owner_ids: set[int] | None = None
    ) -> list[dict[str, Any]]:
        """Список персонала беседы (ранг >= 1 + владелец) для удобного выбора в меню логов."""
        cur = await self.conn.execute(
            """
            SELECT cm.user_id, cm.rank_level, cm.nickname, u.full_name, u.username_display
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ? AND cm.rank_level >= 1
            ORDER BY cm.rank_level DESC, u.full_name ASC
            """,
            (chat_id,),
        )
        rows = [dict(r) for r in await cur.fetchall()]
        seen = {int(r["user_id"]) for r in rows}

        chat = await self.ensure_chat(chat_id)
        extra_ids: list[int] = []
        if chat.get("owner_id"):
            extra_ids.append(int(chat["owner_id"]))
        if owner_ids:
            extra_ids.extend(owner_ids)
        for uid in extra_ids:
            if uid not in seen:
                seen.add(uid)
                m = await self.get_member_with_user(chat_id, uid)
                rows.insert(
                    0,
                    {
                        "user_id": uid,
                        "rank_level": CREATOR_RANK_LEVEL,
                        "nickname": m.get("nickname"),
                        "full_name": m.get("full_name") or f"Владелец {uid}",
                        "username_display": m.get("username_display"),
                    },
                )
        return rows

    # ==========================================================================
    # Цитатник беседы (chat_quotes)
    # ==========================================================================
    async def add_quote(
        self,
        chat_id: int,
        author_id: int | None,
        author_name: str,
        quote_text: str,
        added_by: int,
    ) -> dict[str, Any]:
        now = int(time.time())
        cur = await self.conn.execute(
            """
            INSERT INTO chat_quotes (chat_id, author_id, author_name, quote_text, added_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (chat_id, author_id, author_name.strip()[:80], quote_text.strip()[:700], added_by, now),
        )
        qid = int(cur.lastrowid)
        await self.conn.commit()
        return (await self.get_quote_by_id(chat_id, qid)) or {
            "id": qid,
            "chat_id": chat_id,
            "author_id": author_id,
            "author_name": author_name,
            "quote_text": quote_text,
            "added_by": added_by,
            "created_at": now,
        }

    async def get_quote_by_id(self, chat_id: int, quote_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM chat_quotes WHERE chat_id = ? AND id = ?",
            (chat_id, quote_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_random_quote(self, chat_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM chat_quotes WHERE chat_id = ? ORDER BY RANDOM() LIMIT 1",
            (chat_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def list_quotes(
        self,
        chat_id: int,
        author_id: int | None = None,
        limit: int = 8,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        if author_id is not None:
            cur_cnt = await self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM chat_quotes WHERE chat_id = ? AND author_id = ?",
                (chat_id, author_id),
            )
            cnt_row = await cur_cnt.fetchone()
            total = int(cnt_row["cnt"]) if cnt_row else 0
            cur = await self.conn.execute(
                """
                SELECT * FROM chat_quotes
                WHERE chat_id = ? AND author_id = ?
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (chat_id, author_id, limit, offset),
            )
        else:
            cur_cnt = await self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM chat_quotes WHERE chat_id = ?",
                (chat_id,),
            )
            cnt_row = await cur_cnt.fetchone()
            total = int(cnt_row["cnt"]) if cnt_row else 0
            cur = await self.conn.execute(
                """
                SELECT * FROM chat_quotes
                WHERE chat_id = ?
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (chat_id, limit, offset),
            )
        return [dict(r) for r in await cur.fetchall()], total

    async def delete_quote(self, chat_id: int, quote_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM chat_quotes WHERE chat_id = ? AND id = ?",
            (chat_id, quote_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # ==========================================================================
    # Календарь дней рождения (birth_day / birth_month)
    # ==========================================================================
    async def set_birthday(
        self, chat_id: int, user_id: int, day: int, month: int
    ) -> None:
        await self.ensure_member(chat_id, user_id)
        await self.conn.execute(
            """
            UPDATE chat_members
            SET birth_day = ?, birth_month = ?, last_bday_greet_year = 0
            WHERE chat_id = ? AND user_id = ?
            """,
            (day, month, chat_id, user_id),
        )
        await self.conn.commit()

    async def clear_birthday(self, chat_id: int, user_id: int) -> None:
        await self.ensure_member(chat_id, user_id)
        await self.conn.execute(
            """
            UPDATE chat_members
            SET birth_day = NULL, birth_month = NULL, last_bday_greet_year = 0
            WHERE chat_id = ? AND user_id = ?
            """,
            (chat_id, user_id),
        )
        await self.conn.commit()

    async def list_chat_birthdays(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.user_id, cm.birth_day, cm.birth_month, cm.nickname,
                   u.full_name, u.username_display
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ? AND cm.birth_day IS NOT NULL AND cm.birth_month IS NOT NULL
            ORDER BY cm.birth_month ASC, cm.birth_day ASC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def list_due_birthdays_today(
        self, day: int, month: int, year: int
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.chat_id, cm.user_id, cm.birth_day, cm.birth_month, cm.nickname,
                   u.full_name, u.username_display
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.birth_day = ? AND cm.birth_month = ? AND cm.last_bday_greet_year < ?
            """,
            (day, month, year),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Система достижений (user_achievements)
    # ==========================================================================
    async def unlock_achievement(
        self, chat_id: int, user_id: int, ach_id: str
    ) -> bool:
        now = int(time.time())
        cur = await self.conn.execute(
            """
            INSERT OR IGNORE INTO user_achievements (chat_id, user_id, ach_id, unlocked_at)
            VALUES (?, ?, ?, ?)
            """,
            (chat_id, user_id, ach_id, now),
        )
        await self.conn.commit()
        return cur.rowcount == 1

    async def list_user_achievements(
        self, chat_id: int, user_id: int
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT ach_id, unlocked_at
            FROM user_achievements
            WHERE chat_id = ? AND user_id = ?
            ORDER BY unlocked_at ASC
            """,
            (chat_id, user_id),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Анонимные признания (чаты участника и список ограниченных)
    # ==========================================================================
    async def list_user_chats_for_confession(self, user_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT c.chat_id, c.title, cm.confession_banned, cm.last_confession_at
            FROM chat_members cm
            JOIN chats c ON c.chat_id = cm.chat_id
            WHERE cm.user_id = ?
            ORDER BY cm.last_seen_at DESC
            """,
            (user_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def list_confession_banned_members(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.user_id, cm.nickname, cm.rank_level, u.full_name, u.username_display
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ? AND cm.confession_banned = 1
            ORDER BY u.full_name ASC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Аналитика чата по часам (МСК) и отчёт по работе администрации
    # ==========================================================================
    async def record_hourly_stat(
        self,
        chat_id: int,
        day_key: str,
        hour_msk: int,
        *,
        messages_delta: int = 0,
        joins_delta: int = 0,
    ) -> None:
        hour_msk = max(0, min(23, int(hour_msk)))
        await self.conn.execute(
            """
            INSERT INTO chat_hourly_stats (chat_id, day_key, hour_msk, messages_count, joins_count)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, day_key, hour_msk) DO UPDATE SET
                messages_count = messages_count + excluded.messages_count,
                joins_count = joins_count + excluded.joins_count
            """,
            (chat_id, day_key, hour_msk, int(messages_delta), int(joins_delta)),
        )
        await self.conn.commit()

    async def get_hourly_activity(
        self, chat_id: int, days: int = 7
    ) -> dict[str, Any]:
        days = max(1, min(90, int(days)))
        now_msk = datetime.now(MSK_TZ)
        start_day = (now_msk - timedelta(days=days - 1)).strftime("%Y-%m-%d")
        cur = await self.conn.execute(
            """
            SELECT hour_msk, SUM(messages_count) AS msgs, SUM(joins_count) AS joins
            FROM chat_hourly_stats
            WHERE chat_id = ? AND day_key >= ?
            GROUP BY hour_msk
            """,
            (chat_id, start_day),
        )
        by_hour = {h: 0 for h in range(24)}
        total_messages = 0
        total_joins = 0
        for r in await cur.fetchall():
            h = int(r["hour_msk"])
            m = int(r["msgs"] or 0)
            j = int(r["joins"] or 0)
            if 0 <= h <= 23:
                by_hour[h] = m
            total_messages += m
            total_joins += j

        cutoff_ts = int(time.time()) - days * 86400
        cur_act = await self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM chat_members WHERE chat_id = ? AND last_seen_at >= ?",
            (chat_id, cutoff_ts),
        )
        act_row = await cur_act.fetchone()
        active_members = int(act_row["cnt"]) if act_row else 0

        cur_tot = await self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM chat_members WHERE chat_id = ?",
            (chat_id,),
        )
        tot_row = await cur_tot.fetchone()
        total_members = int(tot_row["cnt"]) if tot_row else 0

        return {
            "days": days,
            "by_hour": by_hour,
            "total_messages": total_messages,
            "total_joins": total_joins,
            "active_members": active_members,
            "total_members": total_members,
        }

    async def get_admin_activity_report(
        self,
        chat_id: int,
        days: int = 7,
        owner_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Отчёт по работе всей администрации беседы за последние N дней."""
        days = max(1, min(90, int(days)))
        cutoff_ts = int(time.time()) - days * 86400
        staff_rows = await self.list_chat_staff_candidates(chat_id, owner_ids=owner_ids)

        # Все наказания/действия модераторов за период
        cur = await self.conn.execute(
            """
            SELECT moderator_id, action, COUNT(*) AS cnt
            FROM punishments
            WHERE chat_id = ? AND created_at >= ? AND moderator_id > 0
            GROUP BY moderator_id, action
            """,
            (chat_id, cutoff_ts),
        )
        actions_map: dict[int, dict[str, int]] = {}
        for r in await cur.fetchall():
            mid = int(r["moderator_id"])
            act = str(r["action"])
            actions_map.setdefault(mid, {})[act] = int(r["cnt"])

        ranks_list = await self.get_ranks(chat_id, ascending=False)
        ranks_by_lvl = {int(rk["level"]): rk for rk in ranks_list}
        today_key = datetime.now(MSK_TZ).strftime("%Y-%m-%d")

        report: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        for st in staff_rows:
            uid = int(st["user_id"])
            seen_ids.add(uid)
            mem = await self.ensure_member(chat_id, uid)
            lvl = int(st["rank_level"])
            rk = ranks_by_lvl.get(lvl)
            acts = actions_map.get(uid, {})
            mutes = acts.get("mute", 0)
            bans = acts.get("ban", 0)
            kicks = acts.get("kick", 0)
            warns = acts.get("warn", 0)
            unactions = acts.get("unmute", 0) + acts.get("unban", 0) + acts.get("unwarn", 0)
            total_actions = mutes + bans + kicks + warns + unactions
            msgs_today = int(mem["messages_today"]) if mem.get("messages_day_key") == today_key else 0
            report.append(
                {
                    "user_id": uid,
                    "full_name": st.get("full_name") or f"ID {uid}",
                    "nickname": (st.get("nickname") or "").strip(),
                    "rank_level": lvl,
                    "rank_name": rk["name"] if rk else f"Ранг {lvl}",
                    "rank_emoji": rk["emoji"] if rk else "⭐️",
                    "mutes": mutes,
                    "bans": bans,
                    "kicks": kicks,
                    "warns": warns,
                    "unactions": unactions,
                    "total_actions": total_actions,
                    "messages_today": msgs_today,
                    "messages_total": int(mem.get("messages_total", 0)),
                    "last_seen_at": int(mem.get("last_seen_at", 0)),
                }
            )

        # Сортируем: сначала по числу действий, затем по рангу и сообщениям
        report.sort(
            key=lambda x: (x["total_actions"], x["rank_level"], x["messages_today"]),
            reverse=True,
        )
        return report

    # ==========================================================================
    # Персональный иммунитет от автомодерации (анти-мат / анти-реклама)
    # ==========================================================================
    async def list_automod_exempt_members(self, chat_id: int) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT cm.user_id, cm.nickname, cm.rank_level, u.full_name, u.username_display
            FROM chat_members cm
            LEFT JOIN users u ON u.user_id = cm.user_id
            WHERE cm.chat_id = ? AND cm.automod_exempt = 1
            ORDER BY u.full_name ASC
            """,
            (chat_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Рекорды CS 1.6 Aim-Тира (чисто статистика и слава, без SV и XP!)
    # ==========================================================================
    async def upsert_aim_record(
        self,
        chat_id: int,
        user_id: int,
        score: int,
        accuracy: int,
        headshots: int,
        avg_reaction_ms: int,
        max_combo: int,
    ) -> tuple[bool, int]:
        """Обновить личный рекорд в тире. Возвращает (побит_личный_рекорд, лучший_счёт)."""
        now = int(time.time())
        cur = await self.conn.execute(
            "SELECT best_score FROM aim_records WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            await self.conn.execute(
                """
                INSERT INTO aim_records (
                    chat_id, user_id, best_score, best_accuracy, best_headshots,
                    best_reaction_ms, best_combo, games_played, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (chat_id, user_id, score, accuracy, headshots, avg_reaction_ms, max_combo, now),
            )
            await self.conn.commit()
            return True, score

        old_best = int(row["best_score"])
        if score > old_best:
            await self.conn.execute(
                """
                UPDATE aim_records
                SET best_score = ?, best_accuracy = ?, best_headshots = ?,
                    best_reaction_ms = ?, best_combo = ?, games_played = games_played + 1, updated_at = ?
                WHERE chat_id = ? AND user_id = ?
                """,
                (score, accuracy, headshots, avg_reaction_ms, max_combo, now, chat_id, user_id),
            )
            await self.conn.commit()
            return True, score

        await self.conn.execute(
            "UPDATE aim_records SET games_played = games_played + 1 WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await self.conn.commit()
        return False, old_best

    async def get_top_aim_records(self, chat_id: int, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT ar.*, cm.nickname, u.full_name, u.username_display
            FROM aim_records ar
            LEFT JOIN users u ON u.user_id = ar.user_id
            LEFT JOIN chat_members cm ON cm.chat_id = ar.chat_id AND cm.user_id = ar.user_id
            WHERE ar.chat_id = ?
            ORDER BY ar.best_score DESC, ar.best_accuracy DESC
            LIMIT ?
            """,
            (chat_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    # ==========================================================================
    # Новогодние поздравления (1 января 00:00 МСК)
    # ==========================================================================
    async def list_due_new_year_chats(self, year: int) -> list[dict[str, Any]]:
        """Все групповые беседы, которым ещё не отправлено новогоднее поздравление в этом году."""
        cur = await self.conn.execute(
            """
            SELECT * FROM chats
            WHERE new_year_enabled = 1
              AND new_year_last_sent_year < ?
              AND chat_id < 0
            ORDER BY chat_id ASC
            """,
            (int(year),),
        )
        return [dict(r) for r in await cur.fetchall()]

