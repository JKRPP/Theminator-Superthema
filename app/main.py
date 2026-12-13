"""FastAPI app: serves the voting page and its JSON API."""

import asyncio
import logging
import os
import secrets
import sqlite3
import tempfile
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel

from . import db, pairing, topics_sync
from .ratelimit import RateLimiter

log = logging.getLogger("superthema")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
SYNC_INTERVAL_SECONDS = int(os.environ.get("SYNC_INTERVAL_SECONDS", "3600"))
COOKIE_NAME = "st_voter"
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") != "0"
MATCHUP_TTL = timedelta(hours=24)

# Per voter and per client IP; shared wifi at tournaments needs a generous IP limit
vote_limit_voter = RateLimiter(30, 60)
vote_limit_ip = RateLimiter(240, 60)
pair_limit_voter = RateLimiter(60, 60)
# Wrong export passwords per client IP, against guessing
export_fail_ip = RateLimiter(10, 15 * 60)

export_auth = HTTPBasic(realm="Superthema export", auto_error=False)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def run_sync(conn, lock: threading.Lock, source: str) -> None:
    """Fetches the CSV and syncs it; failures keep the existing topics."""
    try:
        csv_text = topics_sync.fetch_csv(source)
        with lock:
            count = topics_sync.sync_topics(conn, csv_text)
        log.info("synced %d topics from %s", count, source)
    except Exception:
        log.exception("topic sync from %s failed", source)


async def sync_loop(app: FastAPI) -> None:
    while True:
        await asyncio.to_thread(run_sync, app.state.db, app.state.lock, app.state.topics_url)
        await asyncio.sleep(SYNC_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db = db.connect(os.environ.get("DB_PATH") or db.DB_PATH)
    app.state.lock = threading.Lock()
    app.state.topics_url = os.environ.get("TOPICS_URL", topics_sync.TOPICS_URL)
    task = None
    if os.environ.get("DISABLE_SYNC") != "1":
        task = asyncio.create_task(sync_loop(app))
    yield
    if task:
        task.cancel()
    app.state.db.close()


app = FastAPI(title="Das Superthema", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def voter_cookie(request: Request, call_next):
    """Gives every visitor a random anonymous id, valid for a year."""
    voter_id = request.cookies.get(COOKIE_NAME, "")
    try:
        voter_id = str(uuid.UUID(voter_id))
        is_new = False
    except ValueError:
        voter_id = str(uuid.uuid4())
        is_new = True
    request.state.voter_id = voter_id
    response = await call_next(request)
    if is_new:
        response.set_cookie(
            COOKIE_NAME,
            voter_id,
            max_age=365 * 24 * 3600,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
        )
    return response


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def counts(conn, voter_id: str) -> dict:
    mine = conn.execute("SELECT COUNT(*) FROM votes WHERE voter_id = ?", (voter_id,)).fetchone()[0]
    total = conn.execute("SELECT COUNT(*) FROM votes").fetchone()[0]
    return {"mine": mine, "total": total}


def load_matchup(conn, matchup_id: str, voter_id: str):
    """Returns the matchup if this voter may still act on it, else raises."""
    row = conn.execute("SELECT * FROM matchups WHERE id = ?", (matchup_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Unbekanntes Duell")
    if row["voter_id"] != voter_id:
        raise HTTPException(403, "Dieses Duell gehört zu einer anderen Sitzung")
    if now_utc() - datetime.fromisoformat(row["issued_at"]) > MATCHUP_TTL:
        raise HTTPException(410, "Dieses Duell ist abgelaufen")
    voted = conn.execute("SELECT 1 FROM votes WHERE matchup_id = ?", (matchup_id,)).fetchone()
    if voted or row["skipped_at"]:
        raise HTTPException(409, "Für dieses Duell wurde bereits abgestimmt")
    return row


@app.get("/api/pools")
def get_pools(request: Request):
    with request.app.state.lock:
        return {"pools": pairing.list_pools(request.app.state.db)}


@app.get("/api/stats")
def get_stats(request: Request):
    with request.app.state.lock:
        return counts(request.app.state.db, request.state.voter_id)


@app.get("/api/info")
def get_info():
    """Impressum contact details, configured like the Theminator's."""
    return {
        "name": os.environ.get("IMPRESSUM_NAME", "Max Mustermann"),
        "street": os.environ.get("IMPRESSUM_STREET", "Musterstraße 1"),
        "city": os.environ.get("IMPRESSUM_CITY", "12345 Musterstadt"),
        "email": os.environ.get("IMPRESSUM_EMAIL", "contact@example.com"),
    }


@app.get("/api/pair")
def get_pair(request: Request, format: str, language: str):
    voter_id = request.state.voter_id
    if not pair_limit_voter.allow(voter_id):
        raise HTTPException(429, "Zu viele Anfragen, bitte kurz warten")
    conn = request.app.state.db
    with request.app.state.lock:
        pair = pairing.pick_pair(conn, format, language, voter_id)
        if pair is None:
            raise HTTPException(404, "Für diese Auswahl gibt es zu wenige Themen")
        a, b = pair
        matchup_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO matchups (id, voter_id, topic_a, topic_b, issued_at) VALUES (?, ?, ?, ?, ?)",
            (matchup_id, voter_id, a["id"], b["id"], now_utc().isoformat()),
        )
        return {
            "matchup_id": matchup_id,
            "a": {"text": a["text"], "factsheet": a["factsheet"]},
            "b": {"text": b["text"], "factsheet": b["factsheet"]},
            **counts(conn, voter_id),
        }


class VoteIn(BaseModel):
    matchup_id: str
    result: Literal["A", "B", "TIE"]


class SkipIn(BaseModel):
    matchup_id: str


@app.post("/api/vote")
def post_vote(request: Request, body: VoteIn):
    voter_id = request.state.voter_id
    if not vote_limit_voter.allow(voter_id) or not vote_limit_ip.allow(client_ip(request)):
        raise HTTPException(429, "Zu viele Stimmen, bitte kurz warten")
    conn = request.app.state.db
    with request.app.state.lock:
        row = load_matchup(conn, body.matchup_id, voter_id)
        now = now_utc()
        decision_ms = int((now - datetime.fromisoformat(row["issued_at"])).total_seconds() * 1000)
        conn.execute(
            "INSERT INTO votes (matchup_id, voter_id, result, created_at, decision_ms) VALUES (?, ?, ?, ?, ?)",
            (body.matchup_id, voter_id, body.result, now.isoformat(), decision_ms),
        )
        return counts(conn, voter_id)


@app.post("/api/skip")
def post_skip(request: Request, body: SkipIn):
    conn = request.app.state.db
    with request.app.state.lock:
        load_matchup(conn, body.matchup_id, request.state.voter_id)
        conn.execute(
            "UPDATE matchups SET skipped_at = ? WHERE id = ?",
            (now_utc().isoformat(), body.matchup_id),
        )
    return {"ok": True}


@app.get("/api/export")
def get_export(request: Request, credentials: HTTPBasicCredentials | None = Depends(export_auth)):
    """Downloads a consistent snapshot of the database, behind EXPORT_PASSWORD (any user name)."""
    password = os.environ.get("EXPORT_PASSWORD", "")
    if not password:
        raise HTTPException(404, "Not Found")
    ip = client_ip(request)
    challenge = {"WWW-Authenticate": 'Basic realm="Superthema export"'}
    # Checked before the password, so a locked-out guesser can't learn a correct guess
    if export_fail_ip.exhausted(ip):
        raise HTTPException(429, "Zu viele Fehlversuche, bitte später erneut versuchen")
    if credentials is None:
        raise HTTPException(401, "Passwort erforderlich", headers=challenge)
    if not secrets.compare_digest(credentials.password.encode(), password.encode()):
        export_fail_ip.allow(ip)
        log.warning("wrong export password from %s", ip)
        raise HTTPException(401, "Falsches Passwort", headers=challenge)

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        target = sqlite3.connect(path)
        try:
            with request.app.state.lock:
                request.app.state.db.backup(target)
        finally:
            target.close()
    except Exception:
        os.unlink(path)
        raise
    log.info("database exported to %s", ip)
    filename = f"superthema-{now_utc():%Y-%m-%d}.db"
    return FileResponse(
        path,
        media_type="application/vnd.sqlite3",
        filename=filename,
        headers={"Cache-Control": "no-store"},
        background=BackgroundTask(os.unlink, path),
    )


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
