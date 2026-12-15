"""Picks two topics from one pool for a duel."""

import random
import sqlite3

# Pseudo-format: topics of every format, but a pair always shares one format
BOTH = "BEIDE"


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
    groups: dict[str, list[str]] = {}
    if fmt.upper() == BOTH:
        rows = conn.execute(
            "SELECT id, format FROM topics WHERE active = 1 AND language = ?", (language,)
        )
    else:
        rows = conn.execute(
            "SELECT id, format FROM topics WHERE active = 1 AND format = ? AND language = ?",
            (fmt, language),
        )
    for r in rows:
        groups.setdefault(r["format"], []).append(r["id"])
    # A format needs two topics to form a pair
    groups = {f: ids for f, ids in groups.items() if len(ids) >= 2}
    if not groups:
        return None

    # Each topic is equally likely to appear: formats are weighted by their size
    formats = list(groups)
    weights = [len(groups[f]) for f in formats]

    def sample() -> list[str]:
        return rng.sample(groups[rng.choices(formats, weights)[0]], 2)

    last = conn.execute(
        "SELECT topic_a, topic_b FROM matchups WHERE voter_id = ? ORDER BY issued_at DESC LIMIT 1",
        (voter_id,),
    ).fetchone()
    previous = {last["topic_a"], last["topic_b"]} if last else set()

    only_pair = weights == [2]
    a, b = sample()
    for _ in range(5):
        if {a, b} != previous or only_pair:
            break
        a, b = sample()

    rows = {
        r["id"]: r
        for r in conn.execute(
            "SELECT id, text, factsheet FROM topics WHERE id IN (?, ?)", (a, b)
        )
    }
    return rows[a], rows[b]
