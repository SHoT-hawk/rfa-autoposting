"""Настройки из .env. Переменные, уже заданные в окружении, не перезаписываются."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


@dataclass(frozen=True)
class Settings:
    db_path: Path
    games_path: Path
    tg_bot_token: str
    # На этом компьютере Telegram открывается только через VPN-клиент: socks5h://127.0.0.1:10808.
    # На сервере за границей не нужен.
    tg_proxy: str
    group_id: int
    # Тема «Автопостинг и быстрые ответы»: здесь бот отвечает на вопросы и пишет о сбоях.
    bot_thread_id: int
    routmy_api_key: str
    # Провайдер обрывает соединения с зарубежными серверами после ~16 КБ (проверено 13.10.2026: запрос с
    # выжимкой переписки рвётся на 20-й секунде, через VPN проходит за 5 с). Поэтому rout.my здесь тоже через VPN.
    routmy_proxy: str
    routmy_base_url: str
    routmy_model: str
    routmy_fallbacks: tuple
    routmy_image_model: str
    tz_offset_hours: int = 3

    @property
    def tz(self) -> timezone:
        return timezone(timedelta(hours=self.tz_offset_hours))


def from_env(env_file: Path | None = None) -> Settings:
    load_env_file(env_file or ROOT / ".env")

    def e(key: str, default: str = "") -> str:
        return os.environ.get(key) or default

    return Settings(
        db_path=_path(e("DB_PATH", "data/rfa.db")),
        games_path=_path(e("GAMES_PATH", "config/games.json")),
        tg_bot_token=e("TG_BOT_TOKEN"),
        tg_proxy=e("TG_PROXY"),
        group_id=int(e("TG_GROUP_ID", "-1003073864611")),
        bot_thread_id=int(e("TG_BOT_THREAD_ID", "12229")),
        routmy_api_key=e("ROUTMY_API_KEY"),
        routmy_proxy=e("ROUTMY_PROXY", e("TG_PROXY")),
        routmy_base_url=e("ROUTMY_BASE_URL", "https://api.rout.my/v1").rstrip("/"),
        routmy_model=e("ROUTMY_MODEL", "openai/gpt-6-luna"),
        routmy_fallbacks=tuple(m.strip() for m in e("ROUTMY_FALLBACK_MODELS",
                               "google/gemini-3.6-flash,deepseek/deepseek-v4-flash,z-ai/glm-5.3-flash,google/gemini-3.8-flash").split(",") if m.strip()),
        routmy_image_model=e("ROUTMY_IMAGE_MODEL", "openai/gpt-image-2"),
        tz_offset_hours=int(e("TZ_OFFSET_HOURS", "3")),
    )
