"""Импорт истории из экспорта Telegram Desktop (result.json).

В экспорте нет номера темы у сообщения. Тему восстанавливаем по цепочке ответов: в форуме сообщение
без явного ответа всё равно «отвечает» на служебное сообщение создания темы, а ответ на чужое сообщение
наследует его тему. Сообщение без ответа — общая тема (thread_id = 1, «Болталка»).

Переименования тем в экспорте не привязаны к теме — их бот узнаёт уже вживую. Начальные названия
тем берутся из сообщений создания, текущие — из config/games.json (поле topics).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import db

GENERAL = 1


def flatten_text(value) -> str:
    if isinstance(value, str):
        return value
    parts = []
    for item in value or []:
        parts.append(item if isinstance(item, str) else item.get("text", ""))
    return "".join(parts)


def _utc(m: dict) -> str:
    return datetime.fromtimestamp(int(m["date_unixtime"]), tz=timezone.utc).isoformat()


def import_export(conn, path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_id = int(data["id"])
    chat_id = int(f"-100{raw_id}") if raw_id > 0 else raw_id
    messages = data["messages"]
    by_id = {m["id"]: m for m in messages}
    topics = {m["id"]: m for m in messages if m.get("action") == "topic_created"}

    cache: dict[int, int | None] = {}

    def thread_of(m: dict) -> int | None:
        chain = []
        current = m
        result: int | None = GENERAL
        while True:
            if current["id"] in cache:
                result = cache[current["id"]]
                break
            if current["id"] in topics:
                result = current["id"]
                break
            chain.append(current["id"])
            parent_id = current.get("reply_to_message_id")
            if parent_id is None:
                result = GENERAL
                break
            if parent_id in topics:
                result = parent_id
                break
            parent = by_id.get(parent_id)
            if parent is None or len(chain) > 500:
                result = None          # ответ на удалённое сообщение — тему не угадываем
                break
            current = parent
        for mid in chain:
            cache[mid] = result
        return result

    stats = {"messages": 0, "topics": 0, "pins": 0}
    for m in messages:
        if m.get("action") == "topic_created":
            db.add_topic_title(conn, chat_id, m["id"], m.get("title") or "", _utc(m))
            stats["topics"] += 1
            continue
        if m.get("action") == "pin_message" and m.get("message_id"):
            db.add_pin(conn, chat_id, m["message_id"], _utc(m))
            stats["pins"] += 1
            continue
        if m.get("type") != "message":
            continue
        text = flatten_text(m.get("text"))
        media = m.get("media_type") or ("photo" if "photo" in m else None)
        if m.get("poll"):
            poll = m["poll"]
            text = (text + "\nОпрос: " + poll.get("question", "") + " — " +
                    "; ".join(f"{a.get('text')} ({a.get('voters')})" for a in poll.get("answers", []))).strip()
        if not text and not media:
            continue
        db.upsert_message(conn, {
            "chat_id": chat_id, "message_id": m["id"], "thread_id": thread_of(m), "date": _utc(m),
            "author": m.get("from"), "author_id": m.get("from_id"), "text": text, "media": media,
            "reply_to": m.get("reply_to_message_id"), "edited": int(bool(m.get("edited"))), "source": "export",
        })
        stats["messages"] += 1
    conn.commit()
    return stats
