import asyncio
import logging
from threading import Event, Thread

from psycopg.types.json import Jsonb

from . import db
from .agent import run_agent
from .evidence import Insufficient, Ledger
from .provider import OpenAIProvider

log = logging.getLogger(__name__)


def claim():
    with db.connect() as conn:
        conn.execute("""UPDATE runs SET status='failed',finished_at=now(),lease_until=NULL,
            error='Worker interrupted twice.' WHERE status='running' AND lease_until < now() AND attempt>=2""")
        return conn.execute("""WITH candidate AS (
            SELECT id FROM runs WHERE status='queued' OR
              (status='running' AND lease_until < now() AND attempt<2)
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            UPDATE runs SET status='running',started_at=now(),lease_until=now()+interval '100 seconds',
              attempt=attempt+1,transcript='[]',error=NULL FROM candidate
            WHERE runs.id=candidate.id RETURNING runs.*""").fetchone()


def finish(job, status, error=None, report=None):
    with db.connect() as conn:
        # Fence stale workers. The status and report become visible in the same commit.
        won = conn.execute(
            """UPDATE runs SET status=%s,error=%s,finished_at=now(),lease_until=NULL
            WHERE id=%s AND attempt=%s AND status='running' RETURNING id""",
            (status, error, job["id"], job["attempt"]),
        ).fetchone()
        if won and report:
            conn.execute(
                """INSERT INTO reports VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(run_id) DO NOTHING""",
                (
                    job["id"],
                    job["snapshot"],
                    Jsonb(report["brief"]),
                    Jsonb(report["evidence"]),
                    Jsonb(report["calculations"]),
                    report["model"],
                    report["prompt_version"],
                ),
            )


def process(job, provider):
    with db.connect() as conn:
        snapshot = db.load(conn, job["snapshot"])
    ledger = Ledger(snapshot, job["id"])

    def record(transcript):
        with db.connect() as conn:
            conn.execute(
                """UPDATE runs SET transcript=%s WHERE id=%s AND attempt=%s AND status='running'""",
                (Jsonb(transcript), job["id"], job["attempt"]),
            )

    try:
        report = asyncio.run(run_agent(job["question"], ledger, provider, record))
    except Insufficient:
        finish(job, "insufficient_evidence", "Insufficient evidence.")
    except Exception as err:
        log.warning("Run %s failed (%s)", job["id"], type(err).__name__)
        finish(
            job,
            "failed",
            "The live analysis could not finish. The saved brief is available.",
        )
    else:
        finish(job, "succeeded", report=report)


class Worker:
    def __init__(self, provider=None):
        self.provider = provider or OpenAIProvider()
        self.stop = Event()
        self.thread = Thread(target=self.loop, daemon=True, name="filing-worker")

    def loop(self):
        while not self.stop.is_set():
            try:
                job = claim()
                if job:
                    process(job, self.provider)
                    continue
            except Exception:
                log.exception("Queue temporarily unavailable")
            self.stop.wait(0.5)
