"""SQLite connection handling and schema."""

import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("DB_PATH", "superthema.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS topics (
    id          TEXT PRIMARY KEY,
    text        TEXT NOT NULL,
    factsheet   TEXT NOT NULL DEFAULT '',
    language    TEXT NOT NULL,
    format      TEXT NOT NULL,
    occurrences INTEGER NOT NULL DEFAULT 1,
    first_date  TEXT,
    last_date   TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_topics_pool ON topics(language, format, active);

CREATE TABLE IF NOT EXISTS matchups (
    id          TEXT PRIMARY KEY,
    voter_id    TEXT NOT NULL,
    topic_a     TEXT NOT NULL REFERENCES topics(id),
    topic_b     TEXT NOT NULL REFERENCES topics(id),
    issued_at   TEXT NOT NULL,
    skipped_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_matchups_voter ON matchups(voter_id, issued_at);

CREATE TABLE IF NOT EXISTS votes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    matchup_id  TEXT NOT NULL UNIQUE REFERENCES matchups(id),
    voter_id    TEXT NOT NULL,
    result      TEXT NOT NULL CHECK (result IN ('A', 'B', 'TIE')),
    created_at  TEXT NOT NULL,
    decision_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_votes_voter ON votes(voter_id);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Opens a connection with WAL mode, foreign keys and dict-like rows."""
    db_path = Path(path) if path else DB_PATH
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(SCHEMA)
    return conn
