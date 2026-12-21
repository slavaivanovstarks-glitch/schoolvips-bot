"""Конфигурация бота SchoolVips | Менеджер."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent


def _parse_owner_ids(raw: str) -> set[int]:
    ids: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.add(int(part))
        except ValueError:
            continue
    return ids


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_ids: set[int] = field(default_factory=set)
    bot_name: str = "SchoolVips | Менеджер"
    project_name: str = "SchoolVips"
    database_path: Path = BASE_DIR / "data" / "schoolvips.db"
    log_level: str = "INFO"
    a2s_timeout: float = 3.0
    deepgram_api_key: str = ""
    assemblyai_api_key: str = ""
    groq_api_key: str = ""
    openai_api_key: str = ""
    webapp_url: str = ""
    web_port: int = 8080

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "Config":
        load_dotenv(env_path or (BASE_DIR / ".env"))

        bot_token = os.getenv("BOT_TOKEN", "").strip()
        if not bot_token:
            raise RuntimeError(
                "Не указан BOT_TOKEN! Создайте файл .env на основе .env.example "
                "и вставьте токен бота от @BotFather."
            )

        owner_ids = _parse_owner_ids(os.getenv("OWNER_IDS", ""))
        bot_name = os.getenv("BOT_NAME", "SchoolVips | Менеджер").strip() or "SchoolVips | Менеджер"
        project_name = os.getenv("PROJECT_NAME", "SchoolVips").strip() or "SchoolVips"

        raw_db = os.getenv("DATABASE_PATH", "data/schoolvips.db").strip() or "data/schoolvips.db"
        db_path = Path(raw_db)
        if not db_path.is_absolute():
            db_path = BASE_DIR / db_path

        log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"

        try:
            a2s_timeout = float(os.getenv("A2S_TIMEOUT", "3.0"))
            a2s_timeout = max(1.0, min(a2s_timeout, 15.0))
        except ValueError:
            a2s_timeout = 3.0

        deepgram_api_key = os.getenv("DEEPGRAM_API_KEY", "").strip()
        assemblyai_api_key = os.getenv("ASSEMBLYAI_API_KEY", "").strip()
        groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
        openai_api_key = os.getenv("OPENAI_API_KEY", "").strip()

        raw_webapp = (
            os.getenv("WEBAPP_URL", "").strip()
            or os.getenv("BOTHOST_DOMAIN", "").strip()
            or os.getenv("DOMAIN", "").strip()
        ).rstrip("/")
        if raw_webapp and not raw_webapp.startswith(("http://", "https://")):
            raw_webapp = f"https://{raw_webapp}"

        raw_port = os.getenv("PORT", "").strip() or os.getenv("WEB_PORT", "").strip() or "8080"
        try:
            web_port = max(1, min(65535, int(raw_port)))
        except ValueError:
            web_port = 8080

        return cls(
            bot_token=bot_token,
            owner_ids=owner_ids,
            bot_name=bot_name,
            project_name=project_name,
            database_path=db_path,
            log_level=log_level,
            a2s_timeout=a2s_timeout,
            deepgram_api_key=deepgram_api_key,
            assemblyai_api_key=assemblyai_api_key,
            groq_api_key=groq_api_key,
            openai_api_key=openai_api_key,
            webapp_url=raw_webapp,
            web_port=web_port,
        )
