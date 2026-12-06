import hashlib
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from . import db
from .evidence import Strict
from .example import EXAMPLE_PATH, QUESTION
from .source import FILING_INFO, HASH, ROOT
from .worker import Worker


class Submission(Strict):
    question: str = Field(min_length=4, max_length=600)
    snapshot: str = Field(min_length=64, max_length=64)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def create_app(provider=None):
    @asynccontextmanager
    async def lifespan(app):
        worker = None
        if os.getenv("DATABASE_URL"):
            with db.connect() as conn:
                db.schema(conn)
            worker = Worker(provider)
            worker.thread.start()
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
            os.getenv("DATABASE_URL") and (provider or os.getenv("OPENAI_API_KEY"))
        )

    @app.get("/filings")
    def filings():
        published = False
        if os.getenv("DATABASE_URL"):
            with db.connect() as conn:
                published = bool(
                    conn.execute(
                        "SELECT 1 FROM facts WHERE snapshot=%s LIMIT 1", (HASH,)
                    ).fetchone()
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
        client = digest(request.client.host if request.client else "local")
        run_id = uuid4()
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
                raise HTTPException(429, "Run limit reached. Try again in ten minutes.")
            conn.execute(
                """INSERT INTO runs(id,snapshot,owner,client_hash,question,status)
                VALUES (%s,%s,%s,%s,%s,'queued')""",
                (run_id, HASH, owner, client, question),
            )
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
        return run

    static = ROOT / "frontend/dist"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="reviewer")
    return app


app = create_app()
