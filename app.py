import mimetypes
import os
import sqlite3
from datetime import date, datetime

from flask import Flask, g, jsonify, render_template, request

import extractor

try:  # optional: load .env if python-dotenv is installed
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Windows can map .css to the wrong type in its registry, and browsers then refuse the stylesheet.
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("text/javascript", ".js")

MAX_NOTE_CHARS = 20_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, title TEXT, raw TEXT NOT NULL, summary TEXT, project TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
  text TEXT NOT NULL, owner TEXT, due TEXT, priority TEXT DEFAULT 'medium',
  project TEXT, source TEXT, status TEXT DEFAULT 'open', created_at TEXT NOT NULL);
"""


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.getenv("DB_PATH", "organiser.db")

    def db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DB_PATH"])
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    @app.teardown_appcontext
    def close_db(_):
        conn = g.pop("db", None)
        if conn:
            conn.close()

    with sqlite3.connect(app.config["DB_PATH"]) as c:
        c.executescript(SCHEMA)

    # ------------------------------------------------------------------ priority scoring
    def score(task: dict, today: date) -> tuple[int, list[str]]:
        """Explainable ranking: every point comes with a human-readable reason."""
        pts, why = 0, []
        if task["due"]:
            days = (date.fromisoformat(task["due"]) - today).days
            if days < 0:
                pts += 50 + min(-days, 10); why.append(f"overdue by {-days}d")
            elif days == 0:
                pts += 40; why.append("due today")
            elif days == 1:
                pts += 30; why.append("due tomorrow")
            elif days <= 3:
                pts += 20; why.append(f"due in {days}d")
            elif days <= 7:
                pts += 10; why.append(f"due in {days}d")
        pts += {"high": 25, "medium": 10, "low": 0}.get(task["priority"], 10)
        if task["priority"] == "high":
            why.append("marked high priority")
        return pts, why

    def enrich(row) -> dict:
        t = dict(row)
        t["score"], t["why"] = score(t, date.today())
        t["needs_owner"] = not t["owner"]
        t["needs_date"] = not t["due"]
        return t

    # ------------------------------------------------------------------ pages / API
    @app.get("/")
    def index():
        return render_template("index.html", ai_on=extractor.llm_configured())

    @app.post("/api/notes")
    def add_note():
        data = request.get_json(silent=True) or {}
        text = (data.get("text") or "").strip()
        if not text:
            return jsonify(error="Paste some notes first."), 400
        if len(text) > MAX_NOTE_CHARS:
            return jsonify(error=f"Notes are too long ({len(text)} chars). Limit is {MAX_NOTE_CHARS}."), 400
        result = extractor.extract(text)
        title = (data.get("title") or "").strip() or text.splitlines()[0][:60]
        now = datetime.now().isoformat(timespec="seconds")
        conn = db()
        cur = conn.execute("INSERT INTO notes(title,raw,summary,project,created_at) VALUES(?,?,?,?,?)",
                           (title, text, result["summary"], result["project"], now))
        note_id, added, skipped = cur.lastrowid, [], 0
        for t in result["tasks"]:
            dup = conn.execute("SELECT 1 FROM tasks WHERE lower(text)=lower(?) AND status='open' "
                               "AND coalesce(owner,'')=coalesce(?,'')", (t["text"], t["owner"])).fetchone()
            if dup:
                skipped += 1
                continue
            c = conn.execute("INSERT INTO tasks(note_id,text,owner,due,priority,project,source,created_at) "
                             "VALUES(?,?,?,?,?,?,?,?)", (note_id, t["text"], t["owner"], t["due"], t["priority"],
                                                        result["project"], t["source"], now))
            added.append(enrich(conn.execute("SELECT * FROM tasks WHERE id=?", (c.lastrowid,)).fetchone()))
        conn.commit()
        return jsonify(note_id=note_id, summary=result["summary"], project=result["project"], tasks=added,
                       duplicates_skipped=skipped, engine=result["engine"], warning=result.get("warning"))

    @app.get("/api/notes")
    def list_notes():
        rows = db().execute("SELECT id,title,summary,project,created_at FROM notes ORDER BY id DESC").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.delete("/api/notes/<int:nid>")
    def delete_note(nid):
        db().execute("DELETE FROM notes WHERE id=?", (nid,))
        db().commit()
        return "", 204

    @app.get("/api/tasks")
    def list_tasks():
        rows = [enrich(r) for r in db().execute("SELECT * FROM tasks ORDER BY id DESC").fetchall()]
        return jsonify(rows)

    @app.patch("/api/tasks/<int:tid>")
    def update_task(tid):
        data = request.get_json(silent=True) or {}
        allowed = {"status": {"open", "done"}, "priority": set(extractor.PRIORITIES)}
        sets, vals = [], []
        for field in ("status", "priority", "owner", "due", "text", "project"):
            if field in data:
                v = data[field]
                if field in allowed and v not in allowed[field]:
                    return jsonify(error=f"Invalid {field}."), 400
                if field == "due" and v:
                    try:
                        date.fromisoformat(v)
                    except (ValueError, TypeError):
                        return jsonify(error="Due date must be YYYY-MM-DD."), 400
                sets.append(f"{field}=?"); vals.append(v or None)
        if not sets:
            return jsonify(error="Nothing to update."), 400
        db().execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", (*vals, tid))
        db().commit()
        row = db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        return (jsonify(enrich(row)) if row else (jsonify(error="Not found."), 404))

    @app.delete("/api/tasks/<int:tid>")
    def delete_task(tid):
        db().execute("DELETE FROM tasks WHERE id=?", (tid,))
        db().commit()
        return "", 204

    @app.get("/api/plan")
    def plan():
        """Today's plan: my open tasks ranked by score. Tasks owned by others go in 'waiting_on'."""
        open_tasks = [enrich(r) for r in db().execute("SELECT * FROM tasks WHERE status='open'").fetchall()]
        mine = sorted([t for t in open_tasks if t["owner"] in (None, "Me")], key=lambda t: -t["score"])
        waiting = sorted([t for t in open_tasks if t["owner"] not in (None, "Me")], key=lambda t: -t["score"])
        today = date.today().isoformat()
        return jsonify(
            today=today,
            focus=mine[:5],
            later=mine[5:],
            waiting_on=waiting,
            done=db().execute("SELECT count(*) FROM tasks WHERE status='done'").fetchone()[0],
            overdue=sum(1 for t in open_tasks if t["due"] and t["due"] < today),
            needs_attention=sum(1 for t in open_tasks if t["needs_owner"] or t["needs_date"]),
        )

    @app.post("/api/ask")
    def ask():
        q = ((request.get_json(silent=True) or {}).get("question") or "").strip()
        if not q:
            return jsonify(error="Type a question."), 400
        notes = [dict(r) for r in db().execute("SELECT * FROM notes ORDER BY id DESC").fetchall()]
        return jsonify(extractor.answer_question(q, notes, []))

    return app


if __name__ == "__main__":
    create_app().run(debug=os.getenv("FLASK_DEBUG") == "1", port=int(os.getenv("PORT", 5000)))
