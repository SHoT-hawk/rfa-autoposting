"""Чтение сообщений группы для контекста и предложения тем."""
import sqlite3
from pathlib import Path
from rfa.config import from_env

def get_recent_messages(db_path: Path, limit: int = 100) -> str:
    """Последние сообщения из группы (не боты, с текстом)."""
    conn = sqlite3.connect(str(db_path) + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT date, author, text, thread_id
           FROM messages
           WHERE source = 'bot' AND text != ''
           ORDER BY date DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()

    lines = []
    for r in reversed(rows):
        lines.append(f"[{r['date'][:16]}] {r['author'] or '?'}: {r['text'][:300]}")
    return "\n".join(lines)


def get_topic_messages(db_path: Path, thread_id: int, limit: int = 50) -> str:
    """Сообщения из конкретной темы форума."""
    conn = sqlite3.connect(str(db_path) + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT date, author, text
           FROM messages
           WHERE thread_id = ? AND text != ''
           ORDER BY date DESC
           LIMIT ?""",
        (thread_id, limit),
    ).fetchall()
    conn.close()

    lines = []
    for r in reversed(rows):
        lines.append(f"[{r['date'][:16]}] {r['author'] or '?'}: {r['text'][:300]}")
    return "\n".join(lines)


def load_games() -> list:
    """Список серий игр из конфига."""
    import json
    s = from_env()
    with open(s.games_path, encoding="utf-8") as f:
        return json.load(f).get("series", [])
