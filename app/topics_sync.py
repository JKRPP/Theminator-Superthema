"""Pulls topics.csv from the Theminator and upserts the distinct topics into the database."""

import csv
import hashlib
import io
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import httpx

TOPICS_URL = os.environ.get("TOPICS_URL", "http://motion-website/topics.csv")

# Formats that can't be paired meaningfully
EXCLUDED_FORMATS = {"", "unbekannt"}

# Rows used before this date (ISO, YYYY-MM-DD) or without a date are ignored
MIN_DATE = os.environ.get("MIN_DATE", "2016-01-01")


def norm(value: str | None) -> str:
    """Normalizes text for identity comparison: NFC, collapsed whitespace, casefolded."""
    text = unicodedata.normalize("NFC", value or "")
    return re.sub(r"\s+", " ", text).strip().casefold()


def topic_key(text: str, factsheet: str, language: str, fmt: str) -> str:
    """Identifies a distinct topic: same wording and infoslide within one pool."""
    raw = "|".join((norm(text), norm(factsheet), language, fmt))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def fetch_csv(source: str = TOPICS_URL) -> str:
    """Reads the CSV from an http(s) URL or a local file path."""
    if source.startswith(("http://", "https://")):
        response = httpx.get(source, timeout=30, follow_redirects=True)
        response.raise_for_status()
        response.encoding = "utf-8"
        return response.text
    return Path(source).read_text(encoding="utf-8")


def parse_topics(csv_text: str) -> dict[str, dict]:
    """Collapses the CSV rows from MIN_DATE onwards into distinct topics keyed by topic_key."""
    topics: dict[str, dict] = {}
    for row in csv.DictReader(io.StringIO(csv_text)):
        text = unicodedata.normalize("NFC", (row.get("Thema") or "").strip())
        fmt = (row.get("Format") or "").strip()
        language = (row.get("Sprache") or "").strip()
        if not text or not language or fmt in EXCLUDED_FORMATS:
            continue
        date = (row.get("Datum") or "").strip()
        if not date or date < MIN_DATE:
            continue
        factsheet = unicodedata.normalize("NFC", (row.get("Factsheet") or "").strip())
        key = topic_key(text, factsheet, language, fmt)

        existing = topics.get(key)
        if existing is None:
            topics[key] = {
                "id": key,
                "text": text,
                "factsheet": factsheet,
                "language": language,
                "format": fmt,
                "occurrences": 1,
                "first_date": date,
                "last_date": date,
            }
            continue
        existing["occurrences"] += 1
        if date < existing["first_date"]:
            existing["first_date"] = date
        if date > existing["last_date"]:
            existing["last_date"] = date
            # Show the most recent wording (only case/whitespace can differ)
            existing["text"], existing["factsheet"] = text, factsheet
    return topics


def sync_topics(conn: sqlite3.Connection, csv_text: str) -> int:
    """Upserts the parsed topics and deactivates those no longer in the CSV; returns the active count."""
    topics = parse_topics(csv_text)
    if not topics:
        # An empty or broken CSV must not deactivate everything
        raise ValueError("topics.csv contained no usable topics")

    now = datetime.now(timezone.utc).isoformat()
    conn.execute("BEGIN")
    try:
        conn.executemany(
            """
            INSERT INTO topics (id, text, factsheet, language, format, occurrences,
                                first_date, last_date, active, updated_at)
            VALUES (:id, :text, :factsheet, :language, :format, :occurrences,
                    :first_date, :last_date, 1, :now)
            ON CONFLICT(id) DO UPDATE SET
                text = excluded.text,
                factsheet = excluded.factsheet,
                occurrences = excluded.occurrences,
                first_date = excluded.first_date,
                last_date = excluded.last_date,
                active = 1,
                updated_at = excluded.updated_at
            """,
            [{**t, "now": now} for t in topics.values()],
        )
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS current_ids (id TEXT PRIMARY KEY)")
        conn.execute("DELETE FROM current_ids")
        conn.executemany("INSERT INTO current_ids (id) VALUES (?)", [(k,) for k in topics])
        conn.execute(
            "UPDATE topics SET active = 0, updated_at = ? "
            "WHERE active = 1 AND id NOT IN (SELECT id FROM current_ids)",
            (now,),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return len(topics)
