"""Быстрые ответы в теме «Автопостинг и быстрые ответы»: «Когда хайк?», «Какой полигон?», «Какие задачи?».

Вся переписка в модель не влезает, поэтому собираем выжимку под вопрос:
1. справочник игр (config/games.json) с отметкой, какие прошли, а какие впереди;
2. если в вопросе названа игра — последние сообщения её темы;
3. если вопрос про задачи или «что сейчас» — свежие сообщения всех тем за неделю;
4. закреплённые сообщения;
5. полнотекстовый поиск по всей истории.
Темы пересекаются (про Покер рейд пишут и в «Строительно крафтовом»), поэтому поиск идёт по всем темам,
а у каждого сообщения в выжимке подписана тема — модель видит, откуда оно.
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timedelta, timezone

from . import db

MAX_CONTEXT = 70_000          # знаков выжимки
THREAD_RECENT = 120
RECENT_DAYS = 7
RECENT_LIMIT = 200
SEARCH_LIMIT = 60
TASK_WORDS = ("задач", "делать", "сейчас", "текущ", "нового", "новост", "что по", "кто ", "статус", "успеваем")
STOP = {"когда", "какой", "какая", "какие", "каком", "будет", "будут", "где", "что", "как", "это", "для", "все",
        "его", "она", "они", "нас", "нам", "мне", "кто", "там", "уже", "ещё", "еще", "или", "надо", "нужно",
        "есть", "был", "была", "было", "по", "на", "и", "в", "с", "а", "у"}

SYSTEM = """\
Ты — помощник игротехов и мастеров страйкбольного клуба Red Fox Airsoft (РФА). Отвечаешь в рабочей группе.
Отвечай только по выжимке из переписки и справочнику игр ниже. Ничего не придумывай.

Если ответа в выжимке нет — скажи об этом коротко и с юмором, по-свойски, как свой человек в клубе, и подскажи,
у кого или в какой теме уточнить. Шутка — по теме вопроса, без грубости и без выдуманных фактов. Например:
«Не нашёл, когда Рекон воспрянет. Видимо, ещё готовится — копит силы для эпичного возвращения.»
«Не нашёл, кто делает картинки для Хайка. Инициатива, как известно, имеет инициатора — так что, похоже, теперь вы.»

Правила:
— На простой вопрос («когда», «где», «кто») — коротко, 1–8 строк.
— Если просят список, план, анализ, итоги или «что нужно сделать» — разбери материал внимательно и ответь
  подробно и структурно: сгруппируй по играм или по срокам, у каждого пункта — что сделать, кто (если известно)
  и к какому сроку; отдельно — открытые вопросы и что не решено. До 30 строк. Не теряй пункты из переписки,
  но и не выдумывай новых: только то, что есть в материале.
— Без вступлений вроде «Отличный вопрос».
— Даты пиши как «18 октября (сб)». Сегодняшняя дата дана — считай, сколько осталось.
— Если сведения противоречат друг другу — назови оба варианта, приоритет у более свежего сообщения и справочника.
— Темы переиспользуются под следующую игру серии: не путай прошлое проведение игры с будущим, смотри на даты сообщений.
— Сообщение из одной темы может касаться другой игры — смотри на смысл, а не только на тему.
— Ссылайся на сообщения, из которых взят ответ: после утверждения поставь источник в виде (тема, дд.мм)[[номер]],
  где номер — из начала строки сообщения после «#». Например: «Игра 31.10 (Hike and Kill, 13.10)[[12228]]».
  Номер бери только из выжимки, не выдумывай. Не больше трёх источников на ответ; несколько номеров одного источника — через запятую: [[12217, 12220]]. Справочник игр — без номера.
— Без markdown-разметки: обычный текст, списки через «•»."""


def _parse_date(value):
    return date.fromisoformat(value) if value else None


def games_summary(games: dict, today: date) -> str:
    lines = []
    for s in games.get("series", []):
        parts = []
        for ed in s.get("editions", []):
            d, end = _parse_date(ed.get("date")), _parse_date(ed.get("end"))
            if d is None:
                when = "дата не указана в справочнике"
            else:
                last = end or d
                span = d.strftime("%d.%m.%Y") + (f"–{end.strftime('%d.%m.%Y')}" if end else "")
                if last < today:
                    when = f"{span} (прошла)"
                elif d <= today:
                    when = f"{span} (идёт сейчас)"
                else:
                    when = f"{span} (через {(d - today).days} дн.)"
            extra = ", ".join(x for x in (ed.get("name"), ed.get("polygon") and f"полигон {ed['polygon']}",
                                          ed.get("format"), ed.get("note")) if x)
            parts.append(when + (f" — {extra}" if extra else ""))
        topic = games.get("topics", {}).get(str(s.get("thread_id")), "")
        lines.append(f"• {s['name']} (тема «{topic}», ВК {s.get('vk', '—')}): " + "; ".join(parts))
    return "\n".join(lines)


def detect_series(question: str, games: dict) -> list[dict]:
    q = question.lower()
    return [s for s in games.get("series", []) if any(a in q for a in s.get("aliases", []))
            or s["name"].lower() in q]


def fts_query(question: str, extra: list[str] = ()) -> str:
    words = re.findall(r"[\w-]+", question.lower()) + [w.lower() for w in extra]
    terms = []
    for w in words:
        if len(w) < 3 or w in STOP:
            continue
        # Русские окончания срезаем грубо: «полигоне» → «полиг*» найдёт и «полигон», и «полигоны».
        stem = w if len(w) <= 4 else w[:max(4, len(w) - 2)]
        stem = stem.replace('"', "")
        if stem and f'"{stem}"*' not in terms:
            terms.append(f'"{stem}"*')
    return " OR ".join(terms[:20])


def _fmt(row, titles: dict, tz) -> str:
    when = datetime.fromisoformat(row["date"]).astimezone(tz).strftime("%d.%m.%y %H:%M")
    topic = titles.get(row["thread_id"], "?") if row["thread_id"] else "?"
    text = " ".join((row["text"] or f"[{row['media']}]").split())
    if len(text) > 1200:
        text = text[:1200] + "…"
    return f"[#{row['message_id']} | {when} | {topic} | {row['author'] or '—'}] {text}"


def build_context(conn, chat_id: int, question: str, games: dict, tz, now: datetime | None = None,
                  thread_id: int | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(tz).date()
    titles = {int(k): v for k, v in games.get("topics", {}).items()}
    titles.update(db.current_titles(conn, chat_id) or {})
    seen: set[int] = set()
    blocks: list[str] = []
    budget = MAX_CONTEXT

    def add_block(title: str, rows) -> None:
        nonlocal budget
        lines = []
        for r in rows:
            if r["message_id"] in seen:
                continue
            line = _fmt(r, titles, tz)
            if budget - len(line) < 0:
                break
            seen.add(r["message_id"])
            budget -= len(line) + 1
            lines.append(line)
        if lines:
            blocks.append(f"### {title}\n" + "\n".join(lines))

    q = question.lower()
    series = detect_series(question, games)
    # Тема, где задан вопрос: «сделай список…» в теме «2027 год — Планирование» — про то, что обсуждают там.
    if thread_id and thread_id not in (1, None) and thread_id not in {s["thread_id"] for s in series}:
        rows = conn.execute("""SELECT * FROM messages WHERE chat_id = ? AND thread_id = ? AND text != ''
                               ORDER BY date DESC LIMIT ?""", (chat_id, thread_id, THREAD_RECENT)).fetchall()
        add_block(f"Последние сообщения темы «{titles.get(thread_id, thread_id)}», где задан вопрос", reversed(rows))
    for s in series[:3]:
        rows = conn.execute("""SELECT * FROM messages WHERE chat_id = ? AND thread_id = ? AND text != ''
                               ORDER BY date DESC LIMIT ?""", (chat_id, s["thread_id"], THREAD_RECENT)).fetchall()
        add_block(f"Последние сообщения темы игры «{s['name']}»", reversed(rows))

    if any(w in q for w in TASK_WORDS) or not series:
        since = (now - timedelta(days=RECENT_DAYS)).isoformat()
        rows = conn.execute("""SELECT * FROM messages WHERE chat_id = ? AND date >= ? AND length(text) > 15
                               ORDER BY date DESC LIMIT ?""", (chat_id, since, RECENT_LIMIT)).fetchall()
        add_block(f"Свежие сообщения всех тем за {RECENT_DAYS} дней", reversed(rows))

    rows = conn.execute("""SELECT m.* FROM pins p JOIN messages m USING (chat_id, message_id)
                           WHERE p.chat_id = ? ORDER BY p.pinned_at DESC LIMIT 40""", (chat_id,)).fetchall()
    add_block("Закреплённые сообщения", rows)

    match = fts_query(question, [a for s in series for a in s.get("aliases", [])[:1]])
    if match:
        rows = conn.execute(
            """SELECT m.* FROM messages_fts f JOIN messages m ON m.rowid = f.rowid
               WHERE messages_fts MATCH ? AND m.chat_id = ? ORDER BY bm25(messages_fts) LIMIT ?""",
            (match, chat_id, SEARCH_LIMIT * 3)).fetchall()
        # Из найденного предпочитаем свежее: старая переписка о прошлом проведении игры путает модель.
        rows = sorted(rows, key=lambda r: r["date"], reverse=True)[:SEARCH_LIMIT]
        add_block("Найдено поиском по всей истории", sorted(rows, key=lambda r: r["date"]))

    head = (f"Сегодня {today.strftime('%d.%m.%Y')} ({['пн','вт','ср','чт','пт','сб','вс'][today.weekday()]}).\n\n"
            f"### Справочник игр\n{games_summary(games, today)}")
    return head + "\n\n" + "\n\n".join(blocks)


def message_link(chat_id: int, message_id: int, thread_id: int | None) -> str:
    """Ссылка на сообщение закрытой группы: открывается у её участников. Для темы форума — с номером темы."""
    internal = str(chat_id).removeprefix("-100")
    if thread_id and thread_id != 1:
        return f"https://t.me/c/{internal}/{thread_id}/{message_id}"
    return f"https://t.me/c/{internal}/{message_id}"


# (тема, дата)[[12217]] — подпись необязательна; несколько номеров подряд: [[12217]] [[12220]] или [[12217, 12220]].
CITE = re.compile(r"(\([^()\n]{1,80}\))?\s?\[\[([\d,\s]+)\]\]")


def to_html(conn, chat_id: int, text: str) -> str:
    """Отсылки (тема, дата)[[номер]] → ссылки на сообщения. Номер, которого нет в базе, убираем:
    ссылка в никуда хуже, чем никакой. Повтор той же подписи подряд сворачиваем в «(тема, дата) 1, 2»."""
    out, pos, last_label = [], 0, None
    for match in CITE.finditer(text):
        between = text[pos:match.start()]
        out.append(html.escape(between))
        if between.strip():
            last_label = None
        label = match.group(1)
        links = []
        for number in (int(n) for n in re.findall(r"\d+", match.group(2))):
            row = conn.execute("SELECT thread_id FROM messages WHERE chat_id = ? AND message_id = ?",
                               (chat_id, number)).fetchone()
            if row is not None:
                links.append(message_link(chat_id, number, row["thread_id"]))
        if not links:
            out.append(html.escape(label or ""))
        elif label and label != last_label:
            first = f'<a href="{links[0]}">{html.escape(label)}</a>'
            rest = [f'<a href="{u}">{i}</a>' for i, u in enumerate(links[1:], start=2)]
            out.append(" ".join([first, *rest]))
        else:
            pad = "" if not between or between[-1].isspace() else " "
            out.append(pad + " ".join(f'<a href="{u}">↗</a>' for u in links))
        last_label = label or last_label
        pos = match.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def answer(conn, llm, chat_id: int, question: str, games: dict, tz, thread_id: int | None = None,
           preface: str = "") -> str:
    """Ответ в HTML для Telegram (parse_mode=HTML). preface — что сказать перед ответом (например, извинение)."""
    context = build_context(conn, chat_id, question, games, tz, thread_id=thread_id)
    # Рассуждающие модели (glm, luna) тратят лимит на размышления: с 4000 glm-5.3-flash 21.10.2026 не успела ответить.
    text = llm.chat(SYSTEM, f"{context}\n\n### Вопрос\n{question}", max_tokens=12000)
    return (html.escape(preface) + "\n\n" if preface else "") + to_html(conn, chat_id, text)


def load_games(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
