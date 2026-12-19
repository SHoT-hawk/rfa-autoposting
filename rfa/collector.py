"""Бот: складывает сообщения группы игротехов в базу и отвечает на вопросы в своей теме.

Работает через getUpdates (long polling) — белый IP и вебхук не нужны. Номер последнего обработанного
обновления хранится в базе: после перезапуска бот продолжает с того же места. Telegram хранит
необработанные обновления около суток — если бот выключен дольше, сообщения за это время придётся
догрузить новым экспортом из Telegram Desktop (повторный импорт ничего не задваивает).
"""
from __future__ import annotations

import html
import logging
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import answers, db, images
from .llm import LLMError, RoutMy
from .telegram import Telegram, TelegramError

log = logging.getLogger("rfa.collector")
GENERAL = 1


def _author(user: dict | None, chat: dict | None = None) -> tuple[str | None, str | None]:
    if user:
        name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
        return name or user.get("username"), f"user{user['id']}"
    if chat:
        return chat.get("title"), f"channel{chat['id']}"
    return None, None


def message_row(m: dict, edited: bool = False) -> dict | None:
    text = m.get("text") or m.get("caption") or ""
    media, file_id = None, None
    for kind in ("photo", "video", "document", "voice", "video_note", "sticker", "animation", "audio"):
        if kind in m:
            media = kind
            item = m[kind][-1] if kind == "photo" else m[kind]
            file_id = item.get("file_id")
            break
    if m.get("poll"):
        poll = m["poll"]
        text = (text + "\nОпрос: " + poll.get("question", "") + " — " +
                "; ".join(o.get("text", "") for o in poll.get("options", []))).strip()
    if not text and not media:
        return None
    author, author_id = _author(m.get("from"), m.get("sender_chat"))
    thread_id = m.get("message_thread_id") if m.get("is_topic_message") else GENERAL
    reply = m.get("reply_to_message") or {}
    return {
        "chat_id": m["chat"]["id"], "message_id": m["message_id"], "thread_id": thread_id,
        "date": datetime.fromtimestamp(m["date"], tz=timezone.utc).isoformat(),
        "author": author, "author_id": author_id, "text": text, "media": media, "file_id": file_id,
        "reply_to": reply.get("message_id"), "edited": int(edited), "source": "bot",
    }


class Collector:
    def __init__(self, settings):
        self.s = settings
        self.conn = db.connect(settings.db_path)
        self.tg = Telegram(settings.tg_bot_token, settings.tg_proxy)
        self.llm = RoutMy(settings.routmy_api_key, settings.routmy_base_url, settings.routmy_model,
                          settings.routmy_proxy, fallbacks=settings.routmy_fallbacks)
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.me = self.tg.call("getMe")

    def handle(self, update: dict) -> None:
        m = update.get("message") or update.get("edited_message")
        if not m or m["chat"]["id"] != self.s.group_id:
            return
        when = datetime.fromtimestamp(m["date"], tz=timezone.utc).isoformat()
        thread = m.get("message_thread_id")
        if m.get("forum_topic_created") and thread:
            db.add_topic_title(self.conn, m["chat"]["id"], thread, m["forum_topic_created"]["name"], when)
        if m.get("forum_topic_edited", {}).get("name") and thread:
            edit_when = datetime.fromtimestamp(m.get("edit_date") or m["date"], tz=timezone.utc).isoformat()
            db.add_topic_title(self.conn, m["chat"]["id"], thread, m["forum_topic_edited"]["name"], edit_when)
        if m.get("pinned_message"):
            db.add_pin(self.conn, m["chat"]["id"], m["pinned_message"]["message_id"], when)
        row = message_row(m, edited="edited_message" in update)
        if row:
            db.upsert_message(self.conn, row)
        self.conn.commit()

        if "message" in update and not (m.get("from") or {}).get("is_bot"):
            question = self.addressed(m)
            if question is not None:
                self.pool.submit(self.reply, m, question)

    def addressed(self, m: dict) -> str | None:
        """Вопрос к боту или None. Бот отвечает во всех темах, включая свою, только если его позвали:
        @упоминание, ответ на его сообщение или обращение по имени в начале («Льф, когда хайк?»)."""
        text = (m.get("text") or m.get("caption") or "").strip()
        if not text:
            return None
        username = "@" + (self.me.get("username") or "")
        mentioned = username.lower() in text.lower()
        replied = (m.get("reply_to_message") or {}).get("from", {}).get("id") == self.me["id"]
        by_name = re.match(rf"^\s*{re.escape(self.me.get('first_name') or 'Льф')}\b[\s,:!]*", text, re.IGNORECASE)
        if mentioned or replied or by_name:
            question = re.sub(re.escape(username), "", text, flags=re.IGNORECASE)
            if by_name:
                question = question[by_name.end():] if question.startswith(by_name.group(0)) else question
            return question.strip() or None
        return None

    @staticmethod
    def thread_of(m: dict) -> int | None:
        return m.get("message_thread_id") if m.get("is_topic_message") else None

    def reply(self, m: dict, question: str) -> None:
        chat_id, thread = m["chat"]["id"], self.thread_of(m)
        if question.startswith("/"):
            if question.split("@")[0] in ("/start", "/help"):
                self.tg.send(chat_id, HELP, thread, m["message_id"])
            return
        if images.maybe_request(question) and images.wants_picture(self.llm, question):
            self.picture(m, question)
            return
        try:
            self.tg.typing(chat_id, thread)
            games = answers.load_games(self.s.games_path)
            text = answers.answer(self.conn, self.llm, m["chat"]["id"], question, games, self.s.tz,
                                  thread_id=self.thread_of(m))
        except LLMError as exc:
            log.warning("Не ответил на «%s»: %s", question[:80], exc)
            text = html.escape(offended(exc))
        except Exception:
            log.exception("Ошибка при ответе на вопрос")
            text = html.escape(offended(None))
        try:
            self.tg.send(chat_id, text, thread, m["message_id"], html=True)
            log.info("Ответил (%s) на: %s", self.llm.last_model, question[:80])
        except TelegramError as exc:
            log.error("Не отправил ответ: %s", exc)

    def picture(self, m: dict, request: str) -> None:
        chat_id, thread = m["chat"]["id"], self.thread_of(m)
        count, day = images.used_today(self.conn, self.s.tz)
        if count >= images.DAILY_LIMIT:
            self.tg.send(chat_id, f"⚠️ На сегодня лимит картинок исчерпан ({images.DAILY_LIMIT}). Завтра нарисую.",
                         thread, m["message_id"])
            return
        notice = None
        try:
            # Рисование занимает минуту-полторы, а «печатает…» в Telegram гаснет через 5 секунд —
            # без сообщения кажется, что бот отключился.
            notice = self.tg.send(chat_id, "🎨 Рисую, это займёт минуту-полторы…", thread, m["message_id"])
        except TelegramError:
            pass
        try:
            self.tg.typing(chat_id, thread, "upload_photo")
            games = answers.load_games(self.s.games_path)
            # «Сделай картинку и пост…» — текст поста пишем вместе с картинкой.
            post = images.write_post(self.conn, self.llm, chat_id, request, games, self.s.tz) \
                if images.wants_post(request) else None
            prompt = images.build_prompt(self.conn, self.llm, chat_id, request, games, self.s.tz)
            self.tg.typing(chat_id, thread, "upload_photo")
            picture, model = images.draw(self.s, prompt)
            picture = images.add_emblem(picture)
            path = images.save(self.s, picture)
            db.set_meta(self.conn, f"images:{day}", str(count + 1))
            self.conn.commit()
            log.info("Картинка %s (%s) по просьбе: %s", path.name, model, request)
            if post:
                caption = f"Картинка к посту ({model.split('/')[-1]}). Текст поста — следующим сообщением."
            else:
                caption = (f"Нарисовано ({model.split('/')[-1]}). Не то — напишите, что поменять: «Нарисуй…».\n\n"
                           f"Задание:\n{prompt}")
            photo = self.tg.send_photo(chat_id, picture, caption, thread, m["message_id"])
            if post:
                self.tg.send(chat_id, post, thread, photo.get("message_id"))
                log.info("Пост к картинке (%s): %s", self.llm.last_model, post[:80])
            if notice:
                try:
                    self.tg.call("deleteMessage", chat_id=chat_id, message_id=notice["message_id"])
                except TelegramError:
                    pass
        except LLMError as exc:
            log.warning("Не нарисовал «%s»: %s", request[:80], exc)
            self.tg.send(chat_id, offended(exc), thread, m["message_id"])
        except Exception:
            log.exception("Ошибка при рисовании")
            self.tg.send(chat_id, offended(None), thread, m["message_id"])

    def run(self) -> None:
        offset_raw = db.get_meta(self.conn, "tg_offset")
        offset = int(offset_raw) if offset_raw else None
        log.info("Бот @%s слушает группу %s", self.me.get("username"), self.s.group_id)
        while True:
            try:
                updates = self.tg.updates(offset)
            except TelegramError as exc:
                log.warning("%s — повтор через 5 с", exc)
                time.sleep(5)
                continue
            for update in updates:
                try:
                    self.handle(update)
                except Exception:
                    log.exception("Не обработал обновление %s", update.get("update_id"))
                offset = update["update_id"] + 1
                db.set_meta(self.conn, "tg_offset", str(offset))
                self.conn.commit()


# Варианты по каждой причине: одно и то же «извините, ошибка» в чате быстро надоедает.
# Причина в скобках — чтобы игротехи понимали, что случилось на самом деле.
OFFENDED = {
    "reasoning": [
        "Я так глубоко задумался над вашим вопросом, что забыл на него ответить. Стыдно. "
        "(Модель потратила весь лимит на размышления.)",
        "Начал думать над ответом, увлёкся и додумался до того, что ответить уже не успел. "
        "(Модель ушла в рассуждения и не уложилась в лимит.)",
    ],
    "down": [
        "Я увидел, что со мной ни одна ИИ-модель не разговаривает, и расстроился. "
        "(rout.my отвечает «сервис временно недоступен».)",
        "Позвонил всем знакомым нейросетям — ни одна не взяла трубку. Грущу. "
        "(rout.my: модели временно недоступны.)",
        "Хотел ответить, но мои нейросети, кажется, ушли на перекур всей толпой. "
        "(rout.my: «сервис временно недоступен».)",
    ],
    "rate": [
        "Меня немножко загоняли: нейросети просят сбавить темп. (rout.my: слишком много запросов.)",
    ],
    "network": [
        "Пытаюсь дозвониться до нейросетей, а связь всё время рвётся. Похоже, прилёг VPN.",
        "Связь до нейросетей оборвалась на полуслове. Подозреваю VPN.",
    ],
    "key": [
        "У меня забрали ключ от нейросетей, и теперь я просто стою у закрытой двери. (Проблема с ключом rout.my.)",
    ],
    "draw": [
        "Сходил к художникам, а они все сегодня не в духе — ни один не взялся рисовать. "
        "(Все модели рисования на rout.my отказались.)",
        "Хотел нарисовать, но кисточки отобрали: модели рисования не отвечают.",
    ],
    "internal": [
        "Что-то у меня внутри щёлкнуло и сломалось. Подробности — в журнале бота.",
    ],
}
COME_BACK = ["Позовите меня ещё раз через пару минут.", "Попробуйте ещё раз чуть позже — я отойду.",
             "Дайте мне пару минут и спросите снова."]


def offended(exc) -> str:
    """Сообщение о сбое по-человечески: в чате игротехов «HTTP 502» никому ничего не говорит."""
    reason = str(exc or "")
    if exc is None:
        kind = "internal"
    elif "Не удалось нарисовать" in reason:
        kind = "draw"
    elif "exhausted by model reasoning" in reason and "502" not in reason:
        kind = "reasoning"
    elif "HTTP 429" in reason:
        kind = "rate"
    elif "ROUTMY_API_KEY" in reason or "HTTP 401" in reason:
        kind = "key"
    elif "нет связи" in reason and "HTTP" not in reason:
        kind = "network"
    elif any(x in reason for x in ("HTTP 50", "все модели недоступны")):
        kind = "down"
    elif "нет связи" in reason or "недоступен" in reason:
        kind = "network"
    else:
        return f"Что-то пошло не так, и я растерялся: {reason[:200]}. {random.choice(COME_BACK)}"
    return f"{random.choice(OFFENDED[kind])} {random.choice(COME_BACK)}"


HELP = """Я собираю переписку группы и отвечаю на вопросы по ней.
Позовите меня в любой теме: @rfa_autoposting_bot, «Льф, …» или ответом на моё сообщение. Например:
• Когда будет хайк и на каком полигоне?
• Какие текущие задачи по Покер рейду?
• Что решили по стройке для Бенгази?
И рисую картинки: «Нарисуй обложку на Хайк» — в фирменном стиле, с названием и датой.
Отвечаю только по тому, что написано в группе, — если ответа нет, скажу."""
