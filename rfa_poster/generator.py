"""Генерация черновиков через LLM (rout.my)."""
import logging
from pathlib import Path
from rfa.llm import RoutMy
from rfa.config import from_env

log = logging.getLogger("rfa_poster.generator")

_settings = None

def _get_settings():
    global _settings
    if _settings is None:
        _settings = from_env()
    return _settings

def generate_draft(topic_title: str, source_text: str, game_series: str,
                   rubric: str, group_context: str = "") -> str:
    """Генерирует текст поста для ВК."""
    s = _get_settings()
    llm = RoutMy(s.routmy_api_key, s.routmy_base_url, s.routmy_model,
                  s.routmy_proxy, fallbacks=s.routmy_fallbacks)

    prompt = f"""Ты — редактор страйкбольной мастерской группы RED FOX AIRSOFT.
Напиши пост для ВКонтакте. Правила:
- Живой русский язык, без канцелярита и ИИ-штампов («в мире», «погрузитесь», «уникальный опыт»).
- Конкретика: даты, механики, что брать с собой, чем отличается от прошлой игры.
- Атмосфера боевая, без пафоса. Как в разговоре с опытными игроками.
- Если есть ссылки на правила или регистрацию — вставь плейсхолдер [ССЫЛКА].

Рубрика: {rubric}
Серия игр: {game_series}
Тема: {topic_title}

Контекст из обсуждений в группе организаторов:
{source_text[:3000]}

Дополнительный контекст из чата:
{group_context[:2000]}

Напиши готовый пост (300–800 знаков). Без заголовка «Пост:», сразу текст."""
    try:
        result = llm.chat("Ты редактор ВК-группы РФА. Пиши по-русски, живо, конкретно.", prompt)
        log.info("Сгенерирован черновик: %s…", result[:80])
        return result.strip()
    except Exception as exc:
        log.warning("Не сгенерировал черновик: %s", exc)
        return f"[Ошибка генерации: {exc}]\n\nТема: {topic_title}\nРубрика: {rubric}\nСерия: {game_series}"


def suggest_topics(recent_messages: str, games: list) -> list[dict]:
    """Предлагает темы постов на основе недавних обсуждений."""
    s = _get_settings()
    llm = RoutMy(s.routmy_api_key, s.routmy_base_url, s.routmy_model,
                  s.routmy_proxy, fallbacks=s.routmy_fallbacks)

    game_names = "\n".join(
        f"- {g['name']} (ключ: {g['id']}, тема: {g.get('thread_id')})"
        for g in games[:15]
    )

    prompt = f"""Проанализируй обсуждения в чате организаторов страйкбольной мастерской группы RED FOX AIRSOFT
и предложи 3–5 тем для постов ВКонтакте.

Игры РФА:
{game_names}

Последние сообщения из чата:
{recent_messages[:6000]}

Для каждой темы укажи:
1. Заголовок (одна фраза, о чём пост)
2. Для какой игры (ключ серии или null если общее)
3. Рубрика: анонс, механики, лор, регистрация, итоги, закулисье, другое

Формат ответа — JSON-массив:
[{{"title": "...", "game_series": "...", "rubric": "..."}}]

Только JSON, без пояснений."""

    try:
        result = llm.chat("Ты аналитик контента. Отвечай только JSON.", prompt)
        import json
        # Extract JSON from response
        result = result.strip()
        if result.startswith("```"):
            result = result.split("\n", 1)[1].rsplit("\n", 1)[0]
            if result.startswith("json"):
                result = result[4:]
        topics = json.loads(result)
        log.info("Предложено %d тем", len(topics))
        return topics
    except Exception as exc:
        log.warning("Не предложил темы: %s", exc)
        return []
