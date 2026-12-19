"""rout.my — OpenAI-совместимый шлюз (https://api.rout.my/v1).

Модели на rout.my временами лежат: 14.10.2026 gpt-6-luna и gpt-5.6-luna полдня отвечали 502, а gemini и
gpt-5.4-mini работали; 19.10.2026 лежало почти всё, кроме deepseek-v4-flash и glm-5.3-flash. Поэтому основная модель плюс запасные: не ответила основная — спрашиваем следующую.
"""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger("rfa.llm")
# 403/404 — модели нет на rout.my (19.10.2026 так пропала gpt-5.4-mini): пробуем следующую, а не сдаёмся.
TRANSIENT = (403, 404, 429, 500, 502, 503, 504)


class LLMError(Exception):
    pass


class RoutMy:
    def __init__(self, api_key: str, base_url: str, model: str, proxy: str = "", timeout: int = 120, retries: int = 1,
                 fallbacks: tuple[str, ...] = ()):
        self.proxies = {"http": proxy, "https": proxy} if proxy else None
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.fallbacks = tuple(m for m in fallbacks if m and m != model)
        self.timeout = timeout
        self.retries = retries
        self.last_model = model

    def _one(self, model: str, payload: dict) -> str:
        """Ответ одной модели. LLMError с .transient=True — модель недоступна, можно пробовать следующую."""
        payload = {**payload, "model": model}
        for attempt in range(self.retries + 1):
            try:
                resp = requests.post(f"{self.base_url}/chat/completions", json=payload, timeout=self.timeout,
                                     proxies=self.proxies, headers={"Authorization": f"Bearer {self.api_key}"})
            except requests.RequestException as exc:
                if attempt >= self.retries:
                    err = LLMError(f"{model}: нет связи ({type(exc).__name__})")
                    err.transient = True
                    raise err from None
                time.sleep(3)
                continue
            if resp.status_code in TRANSIENT:
                if attempt < self.retries:
                    time.sleep(3)
                    continue
                err = LLMError(f"{model}: HTTP {resp.status_code}")
                err.transient = True
                raise err
            if resp.status_code >= 400:
                err = LLMError(f"{model}: HTTP {resp.status_code}: {resp.text[:200]}")
                # «The output token limit was exhausted by model reasoning» (glm, 21.10.2026) — беда этой модели,
                # а не запроса: следующая модель ответит. Неверный ключ (401) — общая беда, дальше не пробуем.
                err.transient = resp.status_code != 401
                raise err
            try:
                text = resp.json()["choices"][0]["message"]["content"] or ""
            except (ValueError, KeyError, IndexError):
                raise LLMError(f"{model}: непонятный ответ") from None
            if not text.strip():
                err = LLMError(f"{model}: пустой ответ")
                err.transient = True
                raise err
            return text.strip()
        raise LLMError(f"{model}: не ответила")

    def chat(self, system: str, user: str, temperature: float = 0.2, max_tokens: int = 4000) -> str:
        if not self.api_key:
            raise LLMError("Не задан ROUTMY_API_KEY в .env")
        payload = {"temperature": temperature, "max_tokens": max_tokens,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        errors = []
        for model in (self.model, *self.fallbacks):
            try:
                text = self._one(model, payload)
            except LLMError as exc:
                if not getattr(exc, "transient", False):
                    raise
                log.warning("%s — пробую следующую модель", exc)
                errors.append(str(exc))
                continue
            self.last_model = model
            return text
        raise LLMError("rout.my: все модели недоступны (" + "; ".join(errors) + ")")
