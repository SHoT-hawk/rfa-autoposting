"""Точка входа: python -m rfa_poster"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Загружаем .env до импорта всего остального
from rfa.config import load_env_file
load_env_file(ROOT / ".env")

from rfa_poster.app import create_app

if __name__ == "__main__":
    port = int(os.environ.get("POSTER_PORT", "5701"))
    debug = os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "yes")
    app = create_app()
    app.logger.info(f"РФА Автопостинг запущен на http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=debug)
