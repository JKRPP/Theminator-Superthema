"""Picks two topics from one pool for a duel."""

import random
import sqlite3


def list_pools(conn: sqlite3.Connection) -> list[dict]:
    """Returns format/language combinations with at least two active topics."""
    rows = conn.execute(
        """
        SELECT format, language, COUNT(*) AS count
        FROM topics WHERE active = 1
        GROUP BY format, language
        HAVING COUNT(*) >= 2
        ORDER BY count DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def pick_pair(
    conn: sqlite3.Connection,
    fmt: str,
    language: str,
    voter_id: str,
    rng: random.Random | None = None,
) -> tuple[sqlite3.Row, sqlite3.Row] | None:
    """Returns two distinct active topics in random order, avoiding the voter's previous pair."""
    rng = rng or random.Random()
    ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM topics WHERE active = 1 AND format = ? AND language = ?",
            (fmt, language),
        )
    ]
    if len(ids) < 2:
        return None

    last = conn.execute(
        "SELECT topic_a, topic_b FROM matchups WHERE voter_id = ? ORDER BY issued_at DESC LIMIT 1",
        (voter_id,),
    ).fetchone()
    previous = {last["topic_a"], last["topic_b"]} if last else set()

    a, b = rng.sample(ids, 2)
    for _ in range(5):
        if {a, b} != previous or len(ids) == 2:
            break
        a, b = rng.sample(ids, 2)

    rows = {
        r["id"]: r
        for r in conn.execute(
            "SELECT id, text, factsheet FROM topics WHERE id IN (?, ?)", (a, b)
        )
    }
    return rows[a], rows[b]
