"""Минимальный клиент Telegram Bot API."""
from __future__ import annotations

import requests


class TelegramError(Exception):
    pass


class Telegram:
    def __init__(self, token: str, proxy: str = "", timeout: int = 45):
        if not token:
            raise TelegramError("Не задан TG_BOT_TOKEN в .env")
        self.base = f"https://api.telegram.org/bot{token}"
        self.proxy = proxy
        self.timeout = timeout
        self._new_session()

    def _new_session(self) -> None:
        self.session = requests.Session()
        if self.proxy:
            self.session.proxies = {"http": self.proxy, "https": self.proxy}

    def call(self, method: str, **params):
        try:
            resp = self.session.post(f"{self.base}/{method}", json=params, timeout=self.timeout)
        except requests.RequestException as exc:
            # После сбоя VPN соединение в пуле может висеть мёртвым — следующий запрос пойдёт по новому.
            self._new_session()
            # В тексте исключения requests бывает адрес с токеном — наружу отдаём только тип ошибки.
            raise TelegramError(f"Telegram недоступен ({type(exc).__name__})") from None
        try:
            data = resp.json()
        except ValueError:
            raise TelegramError(f"Telegram ответил HTTP {resp.status_code}") from None
        if not data.get("ok"):
            raise TelegramError(f"Telegram: {data.get('description') or resp.status_code}")
        return data["result"]

    def updates(self, offset: int | None, timeout: int = 25) -> list[dict]:
        params = {"timeout": timeout, "allowed_updates": ["message", "edited_message"]}
        if offset is not None:
            params["offset"] = offset
        return self.call("getUpdates", **params)

    def send(self, chat_id: int, text: str, thread_id: int | None = None, reply_to: int | None = None,
             html: bool = False) -> dict:
        params = {"chat_id": chat_id, "text": text[:4096], "link_preview_options": {"is_disabled": True}}
        if html:
            params["parse_mode"] = "HTML"
        if thread_id:
            params["message_thread_id"] = thread_id
        if reply_to:
            params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        return self.call("sendMessage", **params)

    def send_photo(self, chat_id: int, photo: bytes, caption: str = "", thread_id: int | None = None,
                   reply_to: int | None = None) -> dict:
        data = {"chat_id": chat_id, "caption": caption[:1024]}
        if thread_id:
            data["message_thread_id"] = thread_id
        if reply_to:
            data["reply_to_message_id"] = reply_to
        try:
            resp = self.session.post(f"{self.base}/sendPhoto", data=data, timeout=(15, 180),
                                     files={"photo": ("image.jpg", photo)})
            result = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise TelegramError(f"Telegram не принял картинку ({type(exc).__name__})") from None
        if not result.get("ok"):
            raise TelegramError(f"Telegram: {result.get('description')}")
        return result["result"]

    def typing(self, chat_id: int, thread_id: int | None = None, action: str = "typing") -> None:
        params = {"chat_id": chat_id, "action": action}
        if thread_id:
            params["message_thread_id"] = thread_id
        try:
            self.call("sendChatAction", **params)
        except TelegramError:
            pass
