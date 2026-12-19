"""python -m rfa import <result.json> | collect | ask "вопрос" | stats"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from . import answers, db
from .config import from_env


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    settings = from_env()
    handlers = [logging.StreamHandler()]
    if (argv[0] if argv else "collect") == "collect":
        # Журнал в файл: окно бота могут закрыть, а причину остановки нужно видеть потом.
        from logging.handlers import RotatingFileHandler
        Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(Path(settings.db_path).parent / "bot.log", maxBytes=2_000_000,
                                            backupCount=3, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    cmd = argv[0] if argv else "collect"

    if cmd == "import":
        from .importer import import_export
        conn = db.connect(settings.db_path)
        print(import_export(conn, Path(argv[1])))
        # Переименования тем экспорт к темам не привязывает — текущие названия берём из справочника,
        # с датой последнего сообщения: всё, что бот узнает о переименованиях позже, окажется новее.
        last = conn.execute("SELECT MAX(date) FROM messages WHERE chat_id = ?", (settings.group_id,)).fetchone()[0]
        for thread_id, title in answers.load_games(settings.games_path).get("topics", {}).items():
            db.add_topic_title(conn, settings.group_id, int(thread_id), title, last)
        conn.commit()
        return 0
    if cmd == "collect":
        from .collector import Collector
        Collector(settings).run()
        return 0
    if cmd == "ask":
        from .llm import RoutMy
        conn = db.connect(settings.db_path)
        games = answers.load_games(settings.games_path)
        question = " ".join(argv[1:])
        if "--context" in argv:
            print(answers.build_context(conn, settings.group_id, question.replace("--context", ""), games, settings.tz))
            return 0
        llm = RoutMy(settings.routmy_api_key, settings.routmy_base_url, settings.routmy_model,
                     settings.routmy_proxy, fallbacks=settings.routmy_fallbacks)
        print(answers.answer(conn, llm, settings.group_id, question, games, settings.tz))
        return 0
    if cmd == "stats":
        conn = db.connect(settings.db_path)
        games = answers.load_games(settings.games_path)
        titles = {int(k): v for k, v in games.get("topics", {}).items()}
        titles.update(db.current_titles(conn, settings.group_id))
        for r in conn.execute("""SELECT thread_id, COUNT(*) n, MAX(date) last FROM messages
                                 GROUP BY thread_id ORDER BY n DESC"""):
            print(f"{r['n']:6} {r['last'][:10]}  {titles.get(r['thread_id'], r['thread_id'])}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
