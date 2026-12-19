"""Flask-приложение: веб-интерфейс автопостинга РФА."""
import functools
import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_urlsafe

from flask import (
    Flask, g, jsonify, redirect, render_template, request, session, url_for,
)

from rfa.config import from_env
from rfa_poster.db import connect as poster_connect, verify_password, create_topic, create_draft, lf_add_reminder
from rfa_poster.topics import get_recent_messages, load_games, get_topic_messages
from rfa_poster.generator import generate_draft, suggest_topics

log = logging.getLogger("rfa_poster")

ROOT = Path(__file__).resolve().parent.parent


def create_app() -> Flask:
    app = Flask(__name__, template_folder=str(ROOT / "rfa_poster" / "templates"),
                static_folder=str(ROOT / "rfa_poster" / "static"))
    app.secret_key = os.environ.get("POSTER_SECRET", token_urlsafe(32))

    s = from_env()
    app.config["POSTER_DB"] = s.db_path.parent / "poster.db"
    app.config["RFA_DB"] = s.db_path
    app.config["GAMES_PATH"] = s.games_path

    # ── Авторизация ──────────────────────────────────────────────

    def login_required(view):
        @functools.wraps(view)
        def wrapped(*a, **kw):
            if not session.get("user"):
                return redirect(url_for("login_page", next=request.path))
            return view(*a, **kw)
        return wrapped

    def get_db() -> sqlite3.Connection:
        if "poster_db" not in g:
            g.poster_db = poster_connect(app.config["POSTER_DB"])
        return g.poster_db

    @app.teardown_appcontext
    def close_db(_exc=None):
        db = g.pop("poster_db", None)
        if db:
            db.close()

    # ── Страницы ─────────────────────────────────────────────────

    @app.route("/login", methods=["GET", "POST"])
    def login_page():
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            db = get_db()
            if verify_password(db, username, password):
                session["user"] = username
                next_url = request.args.get("next") or url_for("queue")
                return redirect(next_url)
            error = "Неверное имя или пароль"
        return render_template("login.html", error=error)

    @app.route("/logout")
    def logout():
        session.pop("user", None)
        return redirect(url_for("login_page"))

    @app.route("/")
    @login_required
    def queue():
        db = get_db()
        drafts = db.execute(
            "SELECT * FROM drafts ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
        topics = db.execute(
            "SELECT * FROM topics WHERE status = 'NEW' ORDER BY created_at DESC"
        ).fetchall()
        ready_count = db.execute(
            "SELECT count(*) FROM drafts WHERE status = 'READY'"
        ).fetchone()[0]
        return render_template("queue.html", drafts=drafts, topics=topics,
                               ready_count=ready_count, user=session["user"])

    # ── Темы ─────────────────────────────────────────────────────

    @app.route("/topics/suggest", methods=["POST"])
    @login_required
    def suggest():
        """Предложить темы на основе обсуждений в группе."""
        recent = get_recent_messages(app.config["RFA_DB"], limit=150)
        games = load_games()
        suggestions = suggest_topics(recent, games)
        db = get_db()
        added = 0
        for s in suggestions:
            if s.get("title"):
                create_topic(db, s["title"],
                             source_text=recent[:500],
                             game_series=s.get("game_series"),
                             rubric=s.get("rubric"))
                added += 1
        return jsonify({"added": added, "topics": suggestions})

    @app.route("/topics/<int:topic_id>/approve", methods=["POST"])
    @login_required
    def approve_topic(topic_id):
        db = get_db()
        db.execute(
            "UPDATE topics SET status = 'APPROVED', approved_at = datetime('now') WHERE id = ?",
            (topic_id,),
        )
        db.commit()
        return redirect(url_for("queue"))

    @app.route("/topics/<int:topic_id>/decline", methods=["POST"])
    @login_required
    def decline_topic(topic_id):
        db = get_db()
        db.execute("UPDATE topics SET status = 'DECLINED' WHERE id = ?", (topic_id,))
        db.commit()
        return redirect(url_for("queue"))

    # ── Черновики ────────────────────────────────────────────────

    @app.route("/drafts/<int:topic_id>/generate", methods=["POST"])
    @login_required
    def generate(topic_id):
        db = get_db()
        topic = db.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if not topic:
            return "Тема не найдена", 404

        # Контекст из группы
        games = load_games()
        game = next((g for g in games if g["id"] == topic["game_series"]), None)
        group_context = ""
        if game:
            group_context = get_topic_messages(app.config["RFA_DB"], game.get("thread_id", 1), limit=50)

        text = generate_draft(
            topic_title=topic["title"],
            source_text=topic["source_text"] or "",
            game_series=topic["game_series"] or "",
            rubric=topic["suggested_rubric"] or "общее",
            group_context=group_context,
        )

        draft_id = create_draft(db, topic_id=topic_id,
                                game_series=topic["game_series"],
                                rubric=topic["suggested_rubric"],
                                text=text, source="web")

        # Пометить тему как одобренную
        db.execute("UPDATE topics SET status = 'APPROVED', approved_at = datetime('now') WHERE id = ?",
                   (topic_id,))
        db.commit()

        return redirect(url_for("view_draft", draft_id=draft_id))

    @app.route("/drafts/<int:draft_id>")
    @login_required
    def view_draft(draft_id):
        db = get_db()
        draft = db.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if not draft:
            return "Черновик не найден", 404
        topic = None
        if draft["topic_id"]:
            topic = db.execute("SELECT * FROM topics WHERE id = ?",
                               (draft["topic_id"],)).fetchone()
        return render_template("draft.html", draft=draft, topic=topic, user=session["user"])

    @app.route("/drafts/<int:draft_id>/approve", methods=["POST"])
    @login_required
    def approve_draft(draft_id):
        """Отметить черновик готовым к публикации."""
        db = get_db()
        db.execute(
            "UPDATE drafts SET status = 'READY', ready_at = datetime('now') WHERE id = ?",
            (draft_id,),
        )
        # Добавить напоминание для Льфа
        lf_add_reminder(db, json.dumps({"type": "draft_ready", "draft_id": draft_id}))
        db.commit()
        return redirect(url_for("queue"))

    @app.route("/drafts/<int:draft_id>/done", methods=["POST"])
    @login_required
    def mark_done(draft_id):
        """Пост скопирован и опубликован вручную."""
        db = get_db()
        vk_link = request.form.get("vk_link", "").strip()
        db.execute(
            "UPDATE drafts SET status = 'DONE', done_at = datetime('now'), vk_link = ? WHERE id = ?",
            (vk_link or None, draft_id),
        )
        db.commit()
        return redirect(url_for("queue"))

    @app.route("/drafts/<int:draft_id>/edit", methods=["POST"])
    @login_required
    def edit_draft(draft_id):
        """Сохранить правку текста."""
        db = get_db()
        text = request.form.get("text", "")
        db.execute("UPDATE drafts SET text = ? WHERE id = ?", (text, draft_id))
        db.commit()
        return redirect(url_for("view_draft", draft_id=draft_id))

    # ── API для Льфа ─────────────────────────────────────────────

    @app.route("/api/lf/ready", methods=["GET"])
    def lf_ready_drafts():
        """Список готовых к публикации черновиков (для Льфа)."""
        db = get_db()
        drafts = db.execute(
            "SELECT id, game_series, rubric, substr(text,1,200) as preview, created_at, ready_at "
            "FROM drafts WHERE status = 'READY' ORDER BY ready_at"
        ).fetchall()
        return jsonify([dict(d) for d in drafts])

    @app.route("/api/lf/create", methods=["POST"])
    def lf_create_draft():
        """Льф создаёт черновик по запросу из Telegram."""
        data = request.get_json(force=True) if request.is_json else {}
        db = get_db()
        draft_id = create_draft(
            db,
            game_series=data.get("game_series"),
            rubric=data.get("rubric", "по запросу"),
            text=data.get("text", ""),
            source="lf_bot",
        )
        # Отметить как READY сразу — Льф уже сгенерировал
        db.execute("UPDATE drafts SET status = 'READY', ready_at = datetime('now') WHERE id = ?",
                   (draft_id,))
        db.commit()
        return jsonify({"draft_id": draft_id, "status": "READY"})

    return app
