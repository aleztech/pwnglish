"""SQLite storage for sessions, turns and feedback."""
import json
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
-- AUTOINCREMENT: the id of something deleted is never given to something new
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    topic TEXT NOT NULL,
    level TEXT NOT NULL,
    voice TEXT NOT NULL,
    report TEXT,
    brief TEXT,              -- the learner's own meeting: who, goal and notes
    retry_of INTEGER         -- the earlier attempt at the same conversation
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    learner TEXT,            -- NULL for the coach's opening line
    coach TEXT NOT NULL,
    feedback TEXT
);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id, id);
-- One card per distinct mistake, practised at growing intervals
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY,
    original TEXT NOT NULL,
    better TEXT NOT NULL,
    said TEXT NOT NULL,      -- the learner's whole answer, for context
    correction TEXT NOT NULL,
    times INTEGER NOT NULL DEFAULT 1,
    box INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (original, better)
);
"""


@contextmanager
def connect():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA secure_delete = ON")  # overwrite what is deleted on disk too
    try:
        with con:
            yield con
    finally:
        con.close()


def init() -> None:
    with connect() as con:
        con.executescript(SCHEMA)
        # Databases from before meetings and retries existed
        columns = {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}
        for name, kind in (("brief", "TEXT"), ("retry_of", "INTEGER")):
            if name not in columns:
                con.execute(f"ALTER TABLE sessions ADD COLUMN {name} {kind}")
        _stop_reusing_ids(con)
        _forget_unanswered(con)
        # Sessions from before practice existed
        if not con.execute("SELECT 1 FROM cards LIMIT 1").fetchone():
            for row in con.execute("SELECT learner, feedback FROM turns WHERE feedback IS NOT NULL"):
                _add_cards(con, row["learner"], json.loads(row["feedback"]))


def _stop_reusing_ids(con: sqlite3.Connection) -> None:
    """Rebuild tables made before their ids were AUTOINCREMENT, keeping every row."""
    for table in ("sessions", "turns"):
        sql = con.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()["sql"]
        if "AUTOINCREMENT" in sql:
            continue
        columns = sql[sql.index("("):].replace("INTEGER PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT", 1)
        con.executescript(f"""PRAGMA foreign_keys = OFF;
            BEGIN;
            CREATE TABLE {table}_new {columns};
            INSERT INTO {table}_new SELECT * FROM {table};
            DROP TABLE {table};
            ALTER TABLE {table}_new RENAME TO {table};
            COMMIT;
            PRAGMA foreign_keys = ON;""")
    con.executescript(SCHEMA)  # the index went with the old table


# Days until a card returns after 1, 2, 3... correct answers in a row
INTERVALS = [1, 3, 7, 21, 60]
LEARNT_BOX = 3


def _add_cards(con: sqlite3.Connection, said: str, feedback: dict) -> None:
    for c in feedback["corrections"]:
        # Making the same mistake again sends its card back to the start
        con.execute(
            """INSERT INTO cards (original, better, said, correction) VALUES (?, ?, ?, ?)
               ON CONFLICT (original, better) DO UPDATE SET
               times = times + 1, box = 0, due_at = datetime('now'), said = excluded.said,
               correction = excluded.correction""",
            (c["original"].strip().lower(), c["better"].strip(), said, json.dumps(c)),
        )


def get_card(card_id: int) -> dict | None:
    with connect() as con:
        row = con.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
    return _decode(row, "correction") if row else None


def due_cards(limit: int = 10) -> list[dict]:
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM cards WHERE due_at <= datetime('now') ORDER BY times DESC, box, id LIMIT ?",
            (limit,),
        ).fetchall()
    return [_decode(r, "correction") for r in rows]


def card_counts() -> dict:
    with connect() as con:
        row = con.execute(
            """SELECT COUNT(*) AS total, COALESCE(SUM(due_at <= datetime('now')), 0) AS due,
               COALESCE(SUM(box = 0), 0) AS open, COALESCE(SUM(box >= ?), 0) AS learnt FROM cards""", (LEARNT_BOX,)
        ).fetchone()
    return dict(row)


def answer_card(card_id: int, right: bool) -> None:
    box = min(get_card(card_id)["box"] + 1, len(INTERVALS)) if right else 0
    delay = f"+{INTERVALS[box - 1]} days" if right else "+0 days"
    with connect() as con:
        con.execute(
            "UPDATE cards SET box = ?, due_at = datetime('now', ?) WHERE id = ?", (box, delay, card_id)
        )


def habits(limit: int = 8) -> list[dict]:
    """The mistakes still to be fixed, most repeated first."""
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM cards WHERE box < ? ORDER BY times DESC, id DESC LIMIT ?",
            (LEARNT_BOX, limit),
        ).fetchall()
    return [_decode(r, "correction") for r in rows]


def progress() -> dict:
    """Per-session figures, oldest first, and the expressions collected along the way."""
    with connect() as con:
        rows = con.execute(
            """SELECT s.id, s.created_at, s.topic, s.voice, s.report, s.brief, t.learner, t.feedback
               FROM sessions s JOIN turns t ON t.session_id = s.id
               WHERE t.learner IS NOT NULL ORDER BY s.id, t.id"""
        ).fetchall()
    sessions, expressions = {}, {}
    for row in rows:
        report = json.loads(row["report"]) if row["report"] else None
        s = sessions.setdefault(row["id"], {
            "id": row["id"], "created_at": row["created_at"], "topic": row["topic"],
            "voice": row["voice"], "answers": 0, "words": 0, "reviewed_words": 0, "corrections": 0,
            "level": report["estimated_level"] if report else None,
            "decision": (report.get("outcome") or {}).get("decision") if report else None,
            "who": json.loads(row["brief"])["who"] if row["brief"] else None,
        })
        words = len(row["learner"].split())
        s["answers"] += 1
        s["words"] += words
        if row["feedback"]:
            feedback = json.loads(row["feedback"])
            s["reviewed_words"] += words
            s["corrections"] += len(feedback["corrections"])
            for e in feedback["expressions"]:
                key = e["expression"].lower()
                expressions.pop(key, None)  # keep the latest example, at the end
                expressions[key] = e
    for s in sessions.values():
        reviewed = s.pop("reviewed_words")
        s["rate"] = round(100 * s["corrections"] / reviewed, 1) if reviewed else None
    return {"sessions": list(sessions.values()), "expressions": list(expressions.values())[::-1][:24]}


def _decode(row: sqlite3.Row, *fields: str) -> dict:
    data = dict(row)
    for field in fields:
        data[field] = json.loads(data[field]) if data[field] else None
    return data


def _forget_unanswered(con: sqlite3.Connection) -> None:
    """Conversations nobody answered aren't listed anywhere, so don't keep their notes either."""
    old = """SELECT id FROM sessions s WHERE created_at < datetime('now', '-1 hour') AND NOT EXISTS
             (SELECT 1 FROM turns WHERE session_id = s.id AND learner IS NOT NULL)"""
    con.execute(f"DELETE FROM turns WHERE session_id IN ({old})")
    con.execute(f"DELETE FROM sessions WHERE id IN ({old})")


def create_session(topic: str, level: str, voice: str, brief: dict | None = None,
                   retry_of: int | None = None) -> int:
    with connect() as con:
        _forget_unanswered(con)
        cur = con.execute(
            "INSERT INTO sessions (topic, level, voice, brief, retry_of) VALUES (?, ?, ?, ?, ?)",
            (topic, level, voice, json.dumps(brief) if brief else None, retry_of),
        )
        return cur.lastrowid


def get_session(session_id: int) -> dict | None:
    with connect() as con:
        row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return _decode(row, "report", "brief") if row else None


def delete_session(session_id: int) -> None:
    """Remove a conversation and the cards that quote it.

    Every attempt at the learner's own meeting carries the same notes, so they all go together.
    """
    with connect() as con:
        ids = {session_id}
        if con.execute("SELECT brief FROM sessions WHERE id = ?", (session_id,)).fetchone()["brief"]:
            links = con.execute("SELECT id, retry_of FROM sessions WHERE retry_of IS NOT NULL").fetchall()
            size = 0
            while size != len(ids):
                size = len(ids)
                for link in links:
                    if ids & {link["id"], link["retry_of"]}:
                        ids |= {link["id"], link["retry_of"]}
        for each in ids:
            con.execute(
                "DELETE FROM cards WHERE said IN (SELECT learner FROM turns WHERE session_id = ?)", (each,)
            )
            con.execute("UPDATE sessions SET retry_of = NULL WHERE retry_of = ?", (each,))
            con.execute("DELETE FROM turns WHERE session_id = ?", (each,))
            con.execute("DELETE FROM sessions WHERE id = ?", (each,))


def add_turn(session_id: int, learner: str | None, coach: str) -> int:
    """Fails with sqlite3.IntegrityError if the conversation was deleted meanwhile."""
    with connect() as con:
        cur = con.execute(
            "INSERT INTO turns (session_id, learner, coach) VALUES (?, ?, ?)",
            (session_id, learner, coach),
        )
        return cur.lastrowid


def save_feedback(turn_id: int, feedback: dict) -> None:
    with connect() as con:
        row = con.execute("SELECT learner FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if not row:
            return  # deleted while it was being reviewed: leave nothing behind
        con.execute("UPDATE turns SET feedback = ? WHERE id = ?", (json.dumps(feedback), turn_id))
        _add_cards(con, row["learner"], feedback)


def undo_answer(session_id: int) -> str | None:
    """Take back the latest answer, with the reply and findings it led to. Returns what it said."""
    with connect() as con:
        row = con.execute(
            "SELECT id, learner FROM turns WHERE session_id = ? ORDER BY id DESC LIMIT 1", (session_id,)
        ).fetchone()
        if not row or row["learner"] is None:
            return None
        said = (row["learner"],)
        con.execute("DELETE FROM cards WHERE said = ? AND times = 1", said)
        # A mistake made before as well keeps its card, without quoting this answer
        con.execute("UPDATE cards SET times = times - 1, said = original WHERE said = ?", said)
        con.execute("DELETE FROM turns WHERE id = ?", (row["id"],))
        return row["learner"]


def unfinished() -> dict | None:
    """The latest conversation of the past week left halfway, if nothing has been finished since."""
    with connect() as con:
        row = con.execute(
            """SELECT id, topic, voice, brief, report FROM sessions s
               WHERE created_at > datetime('now', '-7 days')
               AND EXISTS (SELECT 1 FROM turns WHERE session_id = s.id AND learner IS NOT NULL)
               ORDER BY id DESC LIMIT 1"""
        ).fetchone()
    if not row or row["report"]:
        return None
    brief = json.loads(row["brief"]) if row["brief"] else {}
    return {"id": row["id"], "topic": row["topic"], "voice": row["voice"], "who": brief.get("who")}


def save_report(session_id: int, report: dict) -> None:
    with connect() as con:
        con.execute("UPDATE sessions SET report = ? WHERE id = ?", (json.dumps(report), session_id))


def get_turns(session_id: int) -> list[dict]:
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM turns WHERE session_id = ? ORDER BY id", (session_id,)
        ).fetchall()
    return [_decode(r, "feedback") for r in rows]
