import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from . import db
from .evidence import Strict
from .example import EXAMPLE_PATH, QUESTION
from .provider import has_provider_credentials
from .source import FILING_INFO, HASH, ROOT
from .worker import Worker

log = logging.getLogger(__name__)


class Submission(Strict):
    question: str = Field(min_length=4, max_length=600)
    snapshot: str = Field(min_length=64, max_length=64)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


_INTERNAL_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _valid_ip(value: str | None):
    if not value:
        return None
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_internal_ip(ip) -> bool:
    return any(ip in net for net in _INTERNAL_NETS)


def client_ip(request: Request) -> str:
    """Resolve the client address, trusting proxy headers only behind a configured proxy."""
    fallback = request.client.host if request.client else "local"
    if not (os.getenv("RENDER") or os.getenv("TRUST_PROXY")):
        return fallback
    direct = _valid_ip(request.headers.get("true-client-ip"))
    if direct is not None:
        return str(direct)
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        ips = [
            ip
            for part in forwarded.split(",")
            if (ip := _valid_ip(part)) is not None
        ]
        for ip in reversed(ips):
            if not _is_internal_ip(ip):
                return str(ip)
        if ips:
            return str(ips[-1])
    return fallback


def create_app(provider=None):
    @asynccontextmanager
    async def lifespan(app):
        worker = None
        if os.getenv("DATABASE_URL"):
            try:
                with db.connect() as conn:
                    db.schema(conn)
                worker = Worker(provider)
                worker.thread.start()
            except Exception as err:
                log.warning(
                    "Database unavailable at startup (%s); serving saved brief only.",
                    type(err).__name__,
                )
        yield
        if worker:
            worker.stop.set()
            worker.thread.join(timeout=1)

    app = FastAPI(title="Vimeo diligence desk", lifespan=lifespan)

    @app.middleware("http")
    async def headers(request, call_next):
        r = await call_next(request)
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith(("/analyses", "/filings")):
            r.headers["Cache-Control"] = "no-store"
        return r

    def available():
        return bool(
            os.getenv("DATABASE_URL") and (provider or has_provider_credentials())
        )

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/filings")
    def filings():
        published = False
        if os.getenv("DATABASE_URL"):
            try:
                with db.connect() as conn:
                    published = bool(
                        conn.execute(
                            "SELECT 1 FROM facts WHERE snapshot=%s LIMIT 1", (HASH,)
                        ).fetchone()
                    )
            except Exception as err:
                log.warning(
                    "Database unavailable in /filings (%s); reporting live=false.",
                    type(err).__name__,
                )
        return {
            "filings": [FILING_INFO],
            "live": available() and published,
            "example_question": QUESTION,
        }

    @app.get("/example")
    def example():
        return json.loads(EXAMPLE_PATH.read_text())

    @app.post("/analyses", status_code=202)
    def submit(form: Submission, request: Request, response: Response):
        if form.snapshot != HASH:
            raise HTTPException(422, "Unknown filing snapshot")
        question = form.question.strip()
        if len(question) < 4:
            raise HTTPException(422, "Enter a question")
        if not available():
            raise HTTPException(
                503, "Live provider unavailable. Open the saved example."
            )
        token = request.cookies.get("reviewer", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
            token = secrets.token_urlsafe(32)
        owner = digest(token)
        client = digest(client_ip(request))
        run_id = uuid4()
        try:
            with db.connect() as conn:
                if not conn.execute(
                    "SELECT 1 FROM facts WHERE snapshot=%s LIMIT 1", (HASH,)
                ).fetchone():
                    raise HTTPException(409, "Filing has not passed ingestion")
                # Serialise the count + insert. Global cap also bounds cloned anonymous sessions.
                conn.execute("SELECT pg_advisory_xact_lock(1837686)")
                limits = conn.execute(
                    """SELECT count(*) AS total,
                    count(*) FILTER(WHERE owner=%s OR client_hash=%s) AS client
                    FROM runs WHERE created_at > now()-interval '10 minutes'""",
                    (owner, client),
                ).fetchone()
                if limits["client"] >= 8 or limits["total"] >= 40:
                    raise HTTPException(
                        429, "Run limit reached. Try again in ten minutes."
                    )
                conn.execute(
                    """INSERT INTO runs(id,snapshot,owner,client_hash,question,status)
                    VALUES (%s,%s,%s,%s,%s,'queued')""",
                    (run_id, HASH, owner, client, question),
                )
        except psycopg.Error as err:
            log.warning("Database unavailable in /analyses (%s)", type(err).__name__)
            raise HTTPException(
                503, "Live database unavailable. Open the saved example."
            ) from err
        response.set_cookie(
            "reviewer",
            token,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https" or bool(os.getenv("RENDER")),
            max_age=86400,
        )
        return {"id": run_id, "status": "queued"}

    @app.get("/analyses/{run_id}")
    def poll(run_id: UUID, request: Request):
        token = request.cookies.get("reviewer")
        if not token or not os.getenv("DATABASE_URL"):
            raise HTTPException(404, "Run not found")
        try:
            with db.connect() as conn:
                run = conn.execute(
                    """SELECT id,status,error,question,snapshot,created_at FROM runs
                    WHERE id=%s AND owner=%s""",
                    (run_id, digest(token)),
                ).fetchone()
                if not run:
                    raise HTTPException(404, "Run not found")
                if run["status"] == "succeeded":
                    run["report"] = conn.execute(
                        """SELECT snapshot,brief,evidence,calculations,model,prompt_version
                        FROM reports WHERE run_id=%s""",
                        (run_id,),
                    ).fetchone()
        except psycopg.Error as err:
            log.warning("Database unavailable in /analyses/{id} (%s)", type(err).__name__)
            raise HTTPException(
                503, "Live database unavailable. Open the saved example."
            ) from err
        return run

    static = ROOT / "frontend/dist"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="reviewer")
    return app


app = create_app()
