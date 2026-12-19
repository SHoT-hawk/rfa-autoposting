"""Картинки по просьбе в теме бота: «Нарисуй картинку на Хайк», «Сделай обложку для Покер рейда, без людей».

1. Текстовая модель составляет задание художнику: берёт игру из справочника и свежую переписку
   (дата, полигон, формат, атмосфера) и фирменный стиль РФА.
2. Модель рисования на rout.my рисует. gpt-image-2 бывает перегружен — тогда пробуем следующую из списка.
   13.10.2026 образец на Хайк нарисовала google/gemini-3-pro-image: русский текст без ошибок.
3. Каждая картинка платная, поэтому лимит в сутки.
"""
from __future__ import annotations

import base64
import io
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from PIL import Image, ImageFilter

from . import answers, db
from .llm import LLMError

EMBLEM = Path(__file__).resolve().parent.parent / "assets" / "emblem.png"
EMBLEM_WIDTH = 0.20          # доля ширины картинки
EMBLEM_MARGIN = 0.035

FALLBACK_MODELS = ("google/gemini-3-pro-image", "openai/gpt-image-1.5")
DAILY_LIMIT = 15
STYLE = """\
Фирменный стиль Red Fox Airsoft (как на обложках групп ВК):
— кинематографичное реалистичное фото, тёмная гамма, высокий контраст, лёгкий туман и плёночное зерно;
— северный лес, поле или руины Ленобласти; бойцы в современном тактическом снаряжении (шлемы, ПНВ, плитники),
  страйкбольные приводы; тёплые акценты — фонари, костёр, сигнальные огни — на холодном синем фоне;
— сверху крупный заголовок: жирный узкий потёртый шрифт заглавными, тёплый бежевый; под ним белый подзаголовок заглавными;
— внизу слева тёмная плашка с белой датой;
— без флагов и шевронов реальных государств и армий, без крови, без логотипов;
— в правом нижнем углу ничего важного: ни людей, ни текста, ни плашек и рамок — просто продолжение фона (туда система ставит эмблему клуба, сам её не рисуй);
— вертикальный формат для постов."""

PROMPT_TASK = """\
Составь задание для модели, рисующей картинку, по просьбе игротеха ниже.
Опирайся на справочник игр и переписку: название игры, дата (как «31.10–01.11.2026»), формат и атмосфера.
Тексты на картинке — только название, короткий подзаголовок и дата, если просьба не говорит иначе. Все надписи в задании
приведи в кавычках ровно так, как они должны выглядеть. Если в просьбе есть пожелания — они важнее стиля.
Ответь только текстом задания, 80–160 слов, на английском, надписи — на языке оригинала."""


PICTURE_WORDS = re.compile(r"картин|обложк|афиш|баннер|изображен|рисун|рису|арт\b|постер|фото|пикч|аватар", re.IGNORECASE)
CLASSIFY = """Определи, просит ли автор сообщения НАРИСОВАТЬ (сгенерировать) картинку прямо сейчас.
«Можешь сделать картинку для Хайка?», «Нарисуй обложку», «Нужна афиша на покер»,
«Сделай картинку и пост, что регистрация закрывается» — да.
«Кто делает картинки для хайка?», «Где картинки с прошлой игры?», «Когда будет афиша?» — нет, это вопросы.
Ответь одним словом: да или нет."""


def maybe_request(text: str) -> bool:
    """Дешёвый фильтр: без слов про картинку модель не спрашиваем."""
    return bool(PICTURE_WORDS.search(text or ""))


REQUEST_VERBS = re.compile(r"\b(сделай|сделайте|нарисуй|нарисуйте|сгенерируй|создай|подготовь|запили|нужн[аоы]|можешь)\b",
                           re.IGNORECASE)
POST_WORDS = re.compile(r"\bпост|анонс|текст\b|подпись|напиши", re.IGNORECASE)


def looks_like_request(text: str) -> bool:
    """Запасной признак, когда модели не отвечают: глагол-просьба и слово про картинку."""
    return bool(REQUEST_VERBS.search(text or "")) and maybe_request(text)


def wants_picture(llm, text: str) -> bool:
    try:
        return llm.chat(CLASSIFY, text, temperature=0, max_tokens=400).strip().lower().startswith("да")
    except LLMError:
        # 19.10.2026 rout.my отвечал 502, классификатор упал, и просьба «сделай картинку и пост» ушла
        # в обычный ответ. Без модели решаем по словам.
        return looks_like_request(text)


def wants_post(text: str) -> bool:
    return bool(POST_WORDS.search(text or ""))


POST_TASK = """Напиши пост для группы игры в ВК и Telegram по просьбе игротеха ниже. Пишет клуб Red Fox Airsoft (РФА) для игроков.
Опирайся на справочник игр и переписку: название игры, даты, полигон, формат, ссылки на регистрацию, если они есть.
Всё, о чём просит игротех (сроки, условия, призыв), — обязательно и точно, как в просьбе. Ничего не выдумывай:
цен, ссылок, количества мест и фактов, которых нет в материале, не пиши.
Тон — живой, по-свойски, как пишут страйкбольные клубы, без канцелярита. 400–900 знаков, 1–3 эмодзи по делу,
короткие абзацы. В конце — понятный призыв к действию. Без markdown-разметки и без хэштегов-простыней (максимум 2).
Ответь только текстом поста."""


def write_post(conn, llm, chat_id: int, request: str, games: dict, tz) -> str:
    context = answers.build_context(conn, chat_id, request, games, tz)
    return llm.chat(POST_TASK, f"{context}\n\n### Просьба\n{request}", temperature=0.7)


def used_today(conn, tz) -> tuple[int, str]:
    day = datetime.now(timezone.utc).astimezone(tz).strftime("%Y-%m-%d")
    return int(db.get_meta(conn, f"images:{day}", "0") or 0), day


def build_prompt(conn, llm, chat_id: int, request: str, games: dict, tz) -> str:
    context = answers.build_context(conn, chat_id, request, games, tz)
    return llm.chat(f"{STYLE}\n\n{PROMPT_TASK}", f"{context}\n\n### Просьба\n{request}", temperature=0.6)


def draw(settings, prompt: str, size: str = "1024x1536") -> tuple[bytes, str]:
    proxies = {"https": settings.routmy_proxy} if settings.routmy_proxy else None
    errors = []
    for model in (settings.routmy_image_model, *FALLBACK_MODELS):
        try:
            resp = requests.post(f"{settings.routmy_base_url}/images/generations", timeout=300, proxies=proxies,
                                 headers={"Authorization": f"Bearer {settings.routmy_api_key}"},
                                 json={"model": model, "prompt": prompt, "size": size, "n": 1})
        except requests.RequestException as exc:
            errors.append(f"{model}: нет связи ({type(exc).__name__})")
            continue
        if resp.status_code >= 400:
            errors.append(f"{model}: HTTP {resp.status_code}")
            continue
        try:
            item = resp.json()["data"][0]
        except (ValueError, KeyError, IndexError):
            errors.append(f"{model}: непонятный ответ")
            continue
        data = item.get("b64_json")
        url = item.get("url") or ""
        if not data and url.startswith("data:"):
            data = url.split(",", 1)[1]
        if data:
            return base64.b64decode(data), model
        if url:
            return requests.get(url, timeout=120, proxies=proxies).content, model
        errors.append(f"{model}: пустой ответ")
        time.sleep(1)
    raise LLMError("Не удалось нарисовать: " + "; ".join(errors))


def add_emblem(image: bytes) -> bytes:
    """Эмблема РФА в правом нижнем углу (слева внизу — плашка с датой). Нет файла эмблемы — картинка как есть."""
    if not EMBLEM.exists():
        return image
    base = Image.open(io.BytesIO(image)).convert("RGBA")
    emblem = Image.open(EMBLEM).convert("RGBA")
    width = int(base.width * EMBLEM_WIDTH)
    emblem = emblem.resize((width, int(emblem.height * width / emblem.width)), Image.LANCZOS)
    margin = int(base.width * EMBLEM_MARGIN)
    x, y = base.width - emblem.width - margin, base.height - emblem.height - margin
    # Мягкая тень, чтобы эмблема не терялась на светлом фоне.
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    alpha = emblem.getchannel("A").point(lambda a: int(a * 0.6))
    shadow.paste(Image.new("RGBA", emblem.size, (0, 0, 0, 255)), (x + 4, y + 6), alpha)
    base = Image.alpha_composite(base, shadow.filter(ImageFilter.GaussianBlur(width // 25)))
    base.alpha_composite(emblem, (x, y))
    out = io.BytesIO()
    # JPEG: PNG весит 1,7 МБ и через VPN грузится в Telegram десятки секунд, JPEG — около 0,4 МБ.
    base.convert("RGB").save(out, "JPEG", quality=92)
    return out.getvalue()


def save(settings, image: bytes) -> Path:
    folder = Path(settings.db_path).parent / "images"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"img_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    path.write_bytes(image)
    return path
