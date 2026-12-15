import os

os.environ["DISABLE_SYNC"] = "1"
os.environ["COOKIE_SECURE"] = "0"

import pytest
from fastapi.testclient import TestClient

from app import db, main, topics_sync

CSV = """Runde,Thema,Factsheet,Sprache,Format,Link,Tournament,Datum,Motion-Typ,Jahr
VR1,Dieses Haus würde X verbieten.,,GERMAN,BP,l1,T1,2016-01-01,,2016
VR2,Dieses  Haus würde X verbieten.,,GERMAN,BP,l2,T2,2019-05-01,,2019
VR3,Dieses Haus würde X verbieten.,Ein Infoslide.,GERMAN,BP,l3,T3,2020-01-01,,2020
VR1,Dieses Haus würde Y erlauben.,,GERMAN,BP,l4,T4,2021-01-01,,2021
VR1,Dieses Haus würde Z fordern.,,GERMAN,OPD,l5,T5,2021-01-01,,2021
VR1,Dieses Haus würde W fordern.,,GERMAN,OPD,l6,T6,2021-01-01,,2021
VR1,Dieses Haus würde Q fordern.,,GERMAN,unbekannt,l7,T7,2021-01-01,,2021
VR1,,,GERMAN,BP,l8,T8,2021-01-01,,2021
VR1,THW ban Q.,,ENGLISH,BP,l9,T9,2021-01-01,,2021
VR2,Dieses Haus würde X verbieten.,,GERMAN,BP,l10,T10,2015-12-31,,2015
VR1,Dieses Haus würde V verbieten.,,GERMAN,BP,l11,T11,2015-06-01,,2015
VR1,Dieses Haus würde U verbieten.,,GERMAN,BP,l12,T12,,,
"""


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    topics_sync.sync_topics(c, CSV)
    yield c
    c.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    with TestClient(main.app) as c:
        topics_sync.sync_topics(main.app.state.db, CSV)
        yield c


def test_norm_collapses_whitespace_and_case():
    assert topics_sync.norm("  Dieses  Haus\n") == topics_sync.norm("dieses haus")


def test_sync_merges_duplicates_and_excludes_bad_rows(conn):
    rows = conn.execute("SELECT * FROM topics ORDER BY format, text").fetchall()
    texts = [(r["format"], r["text"], r["factsheet"]) for r in rows]
    # Whitespace variants merge; a different factsheet stays a separate topic
    x_plain = [t for t in texts if t[1].endswith("X verbieten.") and not t[2]]
    assert len(x_plain) == 1
    assert any(t[2] == "Ein Infoslide." for t in texts)
    assert not any(t[0] == "unbekannt" for t in texts)
    assert all(t[1] for t in texts)
    merged = conn.execute(
        "SELECT occurrences, first_date, last_date FROM topics WHERE factsheet = '' AND text LIKE '%X verbieten.'"
    ).fetchone()
    assert (merged["occurrences"], merged["first_date"], merged["last_date"]) == (2, "2016-01-01", "2019-05-01")


def test_sync_ignores_rows_before_2016_or_undated(conn):
    texts = [r["text"] for r in conn.execute("SELECT text FROM topics")]
    assert not any(t.endswith(("V verbieten.", "U verbieten.")) for t in texts)
    # A pre-2016 use of a later topic counts neither as an occurrence nor towards first_date
    assert conn.execute("SELECT MIN(first_date) FROM topics").fetchone()[0] == "2016-01-01"


def test_sync_deactivates_missing_topics(conn):
    smaller = "\n".join(CSV.splitlines()[:5]) + "\n"
    topics_sync.sync_topics(conn, smaller)
    # Only the three X/Y rows remain; Z, W (OPD) and the English topic drop out but are kept
    assert conn.execute("SELECT COUNT(*) FROM topics WHERE active = 1").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM topics WHERE active = 0").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 6


def test_sync_refuses_empty_csv(conn):
    with pytest.raises(ValueError):
        topics_sync.sync_topics(conn, "Runde,Thema,Factsheet,Sprache,Format\n")
    assert conn.execute("SELECT COUNT(*) FROM topics WHERE active = 1").fetchone()[0] > 0


def test_pools_only_with_two_topics(client):
    pools = client.get("/api/pools").json()["pools"]
    combos = {(p["format"], p["language"]) for p in pools}
    assert combos == {("BP", "GERMAN"), ("OPD", "GERMAN")}


def test_pair_is_from_one_pool(client):
    for _ in range(10):
        data = client.get("/api/pair", params={"format": "OPD", "language": "GERMAN"}).json()
        assert data["a"]["text"] != data["b"]["text"]
        assert {data["a"]["text"], data["b"]["text"]} == {"Dieses Haus würde Z fordern.", "Dieses Haus würde W fordern."}


def test_pair_both_formats_never_mixed(client):
    opd = {"Dieses Haus würde Z fordern.", "Dieses Haus würde W fordern."}
    kinds = set()
    for _ in range(40):
        data = client.get("/api/pair", params={"format": "beide", "language": "GERMAN"}).json()
        texts = {data["a"]["text"], data["b"]["text"]}
        assert texts == opd or not texts & opd
        kinds.add(texts == opd)
    assert kinds == {True, False}


def test_pair_both_formats_skips_small_formats(client):
    # English has only one BP topic, so no pair can be formed
    assert client.get("/api/pair", params={"format": "BEIDE", "language": "ENGLISH"}).status_code == 404


def test_pair_unknown_pool_404(client):
    assert client.get("/api/pair", params={"format": "BP", "language": "ENGLISH"}).status_code == 404


def test_vote_counts_and_once_only(client):
    pair = client.get("/api/pair", params={"format": "BP", "language": "GERMAN"}).json()
    assert (pair["mine"], pair["total"]) == (0, 0)
    res = client.post("/api/vote", json={"matchup_id": pair["matchup_id"], "result": "A"})
    assert res.status_code == 200
    assert res.json() == {"mine": 1, "total": 1}
    again = client.post("/api/vote", json={"matchup_id": pair["matchup_id"], "result": "B"})
    assert again.status_code == 409


def test_vote_from_other_voter_rejected(client):
    pair = client.get("/api/pair", params={"format": "BP", "language": "GERMAN"}).json()
    client.cookies.clear()
    res = client.post("/api/vote", json={"matchup_id": pair["matchup_id"], "result": "TIE"})
    assert res.status_code == 403


def test_skip_then_vote_rejected(client):
    pair = client.get("/api/pair", params={"format": "BP", "language": "GERMAN"}).json()
    assert client.post("/api/skip", json={"matchup_id": pair["matchup_id"]}).status_code == 200
    res = client.post("/api/vote", json={"matchup_id": pair["matchup_id"], "result": "A"})
    assert res.status_code == 409


def test_invalid_result_rejected(client):
    pair = client.get("/api/pair", params={"format": "BP", "language": "GERMAN"}).json()
    res = client.post("/api/vote", json={"matchup_id": pair["matchup_id"], "result": "C"})
    assert res.status_code == 422


def test_export_disabled_without_password(client, monkeypatch):
    monkeypatch.delenv("EXPORT_PASSWORD", raising=False)
    assert client.get("/api/export", auth=("x", "anything")).status_code == 404


def test_export_requires_password(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EXPORT_PASSWORD", "geheim")
    res = client.get("/api/export")
    assert res.status_code == 401
    assert res.headers["www-authenticate"].startswith("Basic")
    assert client.get("/api/export", auth=("x", "falsch")).status_code == 401

    res = client.get("/api/export", auth=("x", "geheim"))
    assert res.status_code == 200
    assert "attachment" in res.headers["content-disposition"]
    copy = tmp_path / "copy.db"
    copy.write_bytes(res.content)
    snapshot = db.sqlite3.connect(copy)
    assert snapshot.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 6
    snapshot.close()


def test_export_locks_out_after_failed_attempts(client, monkeypatch):
    monkeypatch.setenv("EXPORT_PASSWORD", "geheim")
    monkeypatch.setattr(main, "export_fail_ip", main.RateLimiter(3, 60))
    for _ in range(3):
        assert client.get("/api/export", auth=("x", "falsch")).status_code == 401
    # Even the right password is refused while locked out
    assert client.get("/api/export", auth=("x", "geheim")).status_code == 429


def test_index_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "Das Superthema" in res.text
