"""База данных автопостинга: пользователи, темы, черновики."""
import sqlite3
import secrets
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    username    TEXT NOT NULL UNIQUE,
    password    TEXT NOT NULL,  -- sha256(salt + password)
    salt        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS topics (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    source_text     TEXT NOT NULL DEFAULT '',  -- сообщения-источники
    game_series     TEXT,                       -- ключ серии из games.json
    suggested_rubric TEXT,
    status          TEXT NOT NULL DEFAULT 'NEW',  -- NEW, APPROVED, DECLINED
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    approved_at     TEXT
);

CREATE TABLE IF NOT EXISTS drafts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id        INTEGER REFERENCES topics(id),
    game_series     TEXT,
    rubric          TEXT,
    text            TEXT NOT NULL DEFAULT '',
    image_path      TEXT,
    status          TEXT NOT NULL DEFAULT 'DRAFT',  -- DRAFT, READY, DONE
    source          TEXT NOT NULL DEFAULT 'web',     -- web, lf_bot
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    ready_at        TEXT,
    done_at         TEXT,
    vk_link         TEXT
);

-- Статусная таблица для общения с Льфом
CREATE TABLE IF NOT EXISTS lf_queue (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action      TEXT NOT NULL,   -- remind, draft_request
    payload     TEXT,            -- JSON
    status      TEXT NOT NULL DEFAULT 'PENDING',  -- PENDING, DONE
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    done_at     TEXT
);
"""

def connect(path: Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO users (username, password, salt) VALUES (?, ?, ?)",
        ("admin", _hash_password("admin", "changeme"), "changeme"),
    )
    conn.commit()
    return conn

def _hash_password(password: str, salt: str) -> str:
    return hashlib.sha256((salt + password).encode()).hexdigest()

def verify_password(conn: sqlite3.Connection, username: str, password: str) -> bool:
    row = conn.execute("SELECT password, salt FROM users WHERE username = ?", (username,)).fetchone()
    if not row:
        return False
    return _hash_password(password, row["salt"]) == row["password"]

def change_password(conn: sqlite3.Connection, username: str, new_password: str) -> bool:
    salt = secrets.token_hex(16)
    h = _hash_password(new_password, salt)
    conn.execute("UPDATE users SET password = ?, salt = ? WHERE username = ?", (h, salt, username))
    conn.commit()
    return conn.total_changes > 0

def create_topic(conn: sqlite3.Connection, title: str, source_text: str = "",
                 game_series: Optional[str] = None, rubric: Optional[str] = None) -> int:
    cur = conn.execute(
        "INSERT INTO topics (title, source_text, game_series, suggested_rubric) VALUES (?, ?, ?, ?)",
        (title, source_text, game_series, rubric),
    )
    conn.commit()
    return cur.lastrowid

def create_draft(conn: sqlite3.Connection, topic_id: Optional[int] = None,
                 game_series: Optional[str] = None, rubric: Optional[str] = None,
                 text: str = "", source: str = "web") -> int:
    cur = conn.execute(
        "INSERT INTO drafts (topic_id, game_series, rubric, text, source) VALUES (?, ?, ?, ?, ?)",
        (topic_id, game_series, rubric, text, source),
    )
    conn.commit()
    return cur.lastrowid

def lf_add_reminder(conn: sqlite3.Connection, payload: str = "{}") -> int:
    cur = conn.execute(
        "INSERT INTO lf_queue (action, payload) VALUES ('remind', ?)", (payload,)
    )
    conn.commit()
    return cur.lastrowid

def lf_pending(conn: sqlite3.Connection) -> list:
    """Запросы от веб-интерфейса к Льфу."""
    return conn.execute(
        "SELECT * FROM lf_queue WHERE status = 'PENDING' ORDER BY created_at"
    ).fetchall()

def lf_mark_done(conn: sqlite3.Connection, queue_id: int) -> None:
    conn.execute(
        "UPDATE lf_queue SET status = 'DONE', done_at = datetime('now') WHERE id = ?",
        (queue_id,),
    )
    conn.commit()
