"""SQLite: все сообщения группы игротехов, темы и служебные значения.

Сообщение хранится один раз — ключ (chat_id, message_id). История из экспорта Telegram Desktop
и то, что бот видит вживую, ложатся в одну таблицу; правка сообщения обновляет текст.
Поиск — FTS5 по тексту, чтобы быстрые ответы находили старые обсуждения.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    thread_id   INTEGER,              -- тема форума; 1 — «Болталка» (общая тема); NULL — не удалось определить
    date        TEXT NOT NULL,        -- UTC, ISO
    author      TEXT,
    author_id   TEXT,
    text        TEXT NOT NULL DEFAULT '',
    media       TEXT,                 -- photo, video_file, voice_message, sticker…
    file_id     TEXT,                 -- для фото, пришедших через бота: можно скачать позже
    reply_to    INTEGER,
    edited      INTEGER NOT NULL DEFAULT 0,
    source      TEXT NOT NULL,        -- export | bot
    PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS messages_thread_date ON messages (thread_id, date);
CREATE INDEX IF NOT EXISTS messages_date ON messages (date);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    text, content='messages', content_rowid='rowid', tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, text) VALUES (new.rowid, new.text);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE OF text ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
    INSERT INTO messages_fts(rowid, text) VALUES (new.rowid, new.text);
END;

-- История названий темы: темы переиспользуются под следующую игру серии («20.06 Покер рейд» → «10.10 Покер рейд»).
CREATE TABLE IF NOT EXISTS topic_titles (
    chat_id    INTEGER NOT NULL,
    thread_id  INTEGER NOT NULL,
    title      TEXT NOT NULL,
    since      TEXT NOT NULL,
    PRIMARY KEY (chat_id, thread_id, since)
);

CREATE TABLE IF NOT EXISTS pins (
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    pinned_at   TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);

CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""


def connect(path: Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def upsert_message(conn: sqlite3.Connection, m: dict) -> None:
    conn.execute(
        """INSERT INTO messages (chat_id, message_id, thread_id, date, author, author_id, text, media, file_id,
                                 reply_to, edited, source)
           VALUES (:chat_id, :message_id, :thread_id, :date, :author, :author_id, :text, :media, :file_id,
                   :reply_to, :edited, :source)
           ON CONFLICT (chat_id, message_id) DO UPDATE SET
               text = excluded.text, media = COALESCE(excluded.media, media),
               file_id = COALESCE(excluded.file_id, file_id),
               thread_id = COALESCE(thread_id, excluded.thread_id),
               edited = MAX(edited, excluded.edited)""",
        {"file_id": None, "media": None, "reply_to": None, "edited": 0, **m},
    )


def add_topic_title(conn, chat_id: int, thread_id: int, title: str, since: str) -> None:
    conn.execute("INSERT OR IGNORE INTO topic_titles VALUES (?, ?, ?, ?)", (chat_id, thread_id, title, since))


def add_pin(conn, chat_id: int, message_id: int, pinned_at: str) -> None:
    conn.execute("INSERT OR IGNORE INTO pins VALUES (?, ?, ?)", (chat_id, message_id, pinned_at))


def get_meta(conn, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


def current_titles(conn, chat_id: int) -> dict[int, str]:
    rows = conn.execute(
        """SELECT thread_id, title FROM topic_titles t WHERE chat_id = ?
           AND since = (SELECT MAX(since) FROM topic_titles WHERE chat_id = t.chat_id AND thread_id = t.thread_id)""",
        (chat_id,)).fetchall()
    return {r["thread_id"]: r["title"] for r in rows}
