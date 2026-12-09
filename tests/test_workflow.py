import json
import os
import socket
import threading
import time
from uuid import uuid4

import pytest
import uvicorn
from fastapi.testclient import TestClient

from diligence import db, worker
from diligence.api import create_app
from diligence.example import QUESTION
from diligence.provider import has_provider_credentials
from diligence.source import HASH


class ScriptedProvider:
    """TEST DOUBLE ONLY. Reads the returned IDs and quotes before drafting."""

    name = "scripted-provider-test-double"

    async def turn(self, messages, output_limit):
        tools = [m for m in messages if m["role"] == "tool"]
        if not tools:
            specs = [
                ("get_financial_facts", {"metrics": ["oi"]}),
                (
                    "search_filing",
                    {"section": "Statement of operations", "query": "oi"},
                ),
            ]
        elif len(tools) == 2:
            ids = sorted(f["id"] for f in json.loads(tools[0]["content"]))
            specs = [
                ("calculate_metric", {"metric": "operating_bridge", "fact_ids": ids})
            ]
        else:
            c = json.loads(tools[2]["content"])[-1]["id"]
            e = json.loads(tools[1]["content"])[0]
            text = "Operating income improved by {{calc:" + c + "}}."
            draft = {
                "status": "answered",
                "answer": [
                    {
                        "text": text,
                        "evidence": [{"excerpt_id": e["id"], "quote": e["text"]}],
                    }
                ],
                "drivers": [],
                "questions_for_management": [
                    "How much of the {{calc:" + c + "}} improvement can recur?"
                ],
            }
            return {"role": "assistant", "content": json.dumps(draft)}, 120
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": name,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for name, args in specs
            ],
        }, 100


def terminal(client, run_id):
    deadline = time.monotonic() + 95
    while time.monotonic() < deadline:
        r = client.get("/analyses/" + run_id)
        assert r.status_code == 200
        data = r.json()
        if data["status"] not in ("queued", "running"):
            return data
        time.sleep(0.04)
    pytest.fail("Run remained active")


def submit(client, q=QUESTION):
    r = client.post("/analyses", json={"snapshot": HASH, "question": q})
    assert r.status_code == 202, r.text
    return r.json()["id"]


def test_api_worker_ownership_and_limits(database):
    with TestClient(create_app(ScriptedProvider())) as client:
        run_id = submit(client)
        run = terminal(client, run_id)
        assert run["status"] == "succeeded"
        assert run["report"]["model"] == ScriptedProvider.name
        with db.connect() as conn:
            transcript = conn.execute(
                "SELECT transcript FROM runs WHERE id=%s", (run_id,)
            ).fetchone()["transcript"]
            assert [x["tool"] for x in transcript] == [
                "get_financial_facts",
                "search_filing",
                "calculate_metric",
            ]
        assert (
            terminal(client, submit(client, "What was FY2026 operating margin?"))[
                "status"
            ]
            == "insufficient_evidence"
        )
        client.cookies.clear()
        assert client.get("/analyses/" + run_id).status_code == 404
        for _ in range(6):
            submit(client)
        assert (
            client.post(
                "/analyses", json={"snapshot": HASH, "question": QUESTION}
            ).status_code
            == 429
        )
        assert (
            client.post(
                "/analyses", json={"snapshot": "0" * 64, "question": QUESTION}
            ).status_code
            == 422
        )


def test_publish_is_atomic_and_repeatable(database):
    with db.connect() as conn:
        db.publish(conn, database)
        assert conn.execute("SELECT count(*) AS n FROM facts").fetchone()["n"] == len(
            database.facts
        )
        assert conn.execute("SELECT count(*) AS n FROM excerpts").fetchone()[
            "n"
        ] == len(database.excerpts)
        assert (
            len(
                conn.execute(
                    "SELECT * FROM pg_tables WHERE schemaname=current_schema()"
                ).fetchall()
            )
            == 4
        )
        database.hash = "unpublished-test-snapshot"
        database.facts["ending_cash.2024"]["value"] = "0.001"
        with pytest.raises(ValueError, match="tie-out failed"):
            db.publish(conn, database)
        with pytest.raises(ValueError, match="Unpublished"):
            db.load(conn, database.hash)


def test_atomic_claim_expiry_and_idempotent_finish(database):
    run_id = uuid4()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO runs(id,snapshot,owner,client_hash,question,status) VALUES(%s,%s,'owner','client','q','queued')",
            (run_id, HASH),
        )
    first = worker.claim()
    assert first["attempt"] == 1 and worker.claim() is None
    with db.connect() as conn:
        conn.execute("UPDATE runs SET lease_until=now()-interval '1 second'")
    second = worker.claim()
    worker.finish(first, "failed")
    worker.process(second, ScriptedProvider())
    worker.process(second, ScriptedProvider())
    with db.connect() as conn:
        assert (
            conn.execute("SELECT status FROM runs").fetchone()["status"] == "succeeded"
        )
        assert conn.execute("SELECT count(*) AS n FROM reports").fetchone()["n"] == 1
        conn.execute(
            "UPDATE runs SET status='running',lease_until=now()-interval '1 second'"
        )
    assert worker.claim() is None
    with db.connect() as conn:
        assert conn.execute("SELECT status FROM runs").fetchone()["status"] == "failed"


@pytest.mark.skipif(
    os.getenv("RUN_BROWSER") != "1",
    reason="Opt in with RUN_BROWSER=1 after building React",
)
def test_browser_submission_to_clickable_report(database):
    from playwright.sync_api import expect, sync_playwright

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(create_app(ScriptedProvider()), log_level="error")
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=os.getenv("BROWSER_EXECUTABLE") or None
                )
                page = browser.new_page(
                    viewport={"width": 1280, "height": 920}, reduced_motion="reduce"
                )
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}")
                expect(
                    page.get_by_text(
                        "Hand-reviewed saved example (not agent output)", exact=True
                    )
                ).to_be_visible()
                page.get_by_role("button", name="Ask a question").click()
                page.get_by_label("Reviewer question").fill(QUESTION)
                page.get_by_role("button", name="Run analysis").click()
                expect(page.get_by_text("Live analysis", exact=True)).to_be_visible(
                    timeout=15000
                )
                expect(page.locator(".questions .figure")).to_have_text("$5.636M")
                page.locator(".answer .figure").click()
                expect(
                    page.get_by_role("heading", name="Calculation inputs")
                ).to_be_visible()
                expect(
                    page.get_by_role("link", name="Open filing at f-155")
                ).to_have_attribute("href", f"{database.facts['oi.2024']['url']}")
                page.get_by_role("button", name="Close dialog").click()
                page.locator(".source-key").first.click()
                expect(page.locator("blockquote")).to_contain_text("18,683")
                page.keyboard.press("Escape")
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= window.innerWidth"
                )
                assert not errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)


@pytest.mark.skipif(
    os.getenv("LIVE_SMOKE") != "1" or not has_provider_credentials(),
    reason="Live smoke needs LIVE_SMOKE=1 and a funded server-side provider key",
)
def test_live_provider(database):
    with TestClient(create_app()) as client:
        run = terminal(client, submit(client))
        assert run["status"] == "succeeded", run
        assert run["report"]["model"] != ScriptedProvider.name


def test_invalid_draft_never_creates_report(database):
    class MissingEvidenceProvider:
        name = "missing-evidence-test-double"

        async def turn(self, messages, output_limit):
            draft = {
                "status": "answered",
                "answer": [{"text": "Revenue surged.", "evidence": []}],
                "drivers": [],
                "questions_for_management": [],
            }
            return {"role": "assistant", "content": json.dumps(draft)}, 30

    with TestClient(create_app(MissingEvidenceProvider())) as client:
        run = terminal(client, submit(client))
        assert (
            run["status"] == "insufficient_evidence"
            and run["error"] == "Insufficient evidence."
        )
        with db.connect() as conn:
            assert not conn.execute(
                "SELECT run_id FROM reports WHERE run_id=%s", (run["id"],)
            ).fetchone()


@pytest.mark.skipif(os.getenv("RUN_BROWSER") != "1", reason="Opt in with RUN_BROWSER=1")
def test_portable_brief_offline():
    from playwright.sync_api import expect, sync_playwright

    from diligence.source import ROOT

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("BROWSER_EXECUTABLE") or None
        )
        page = browser.new_page(offline=True)
        page.goto((ROOT / "Vimeo-finance-brief.html").as_uri())
        expect(
            page.get_by_text(
                "Hand-reviewed saved example (not agent output)", exact=True
            )
        ).to_be_visible()
        page.get_by_role("button", name="+$5.636M", exact=True).click()
        expect(page.get_by_role("link", name="Open filing at f-155")).to_be_visible()
        browser.close()


def _closed_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.parametrize("with_closed_db", [False, True])
def test_app_boots_and_serves_saved_brief_without_reachable_db(
    monkeypatch, with_closed_db
):
    if with_closed_db:
        port = _closed_port()
        monkeypatch.setenv(
            "DATABASE_URL", f"postgresql://vimeo:pw@127.0.0.1:{port}/vimeo"
        )
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-unused")
    else:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with TestClient(create_app()) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/").status_code == 200
        assert client.get("/example").status_code == 200
        filings = client.get("/filings")
        assert filings.status_code == 200
        assert filings.json()["live"] is False


def test_ingest_non_fatal_when_db_unreachable(monkeypatch, caplog):
    import sys
    from diligence import ingest

    port = _closed_port()
    monkeypatch.setenv("DATABASE_URL", f"postgresql://vimeo:pw@127.0.0.1:{port}/vimeo")
    monkeypatch.setattr(sys, "argv", ["diligence.ingest", "--non-fatal"])
    ingest.main()
    assert "continuing without database" in caplog.text


def test_proxy_rate_limit_isolates_forwarded_clients(monkeypatch):
    runs = []

    class FakeResult:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, query, params=()):
            sql = str(query)
            if "FROM facts" in sql:
                return FakeResult({"ok": 1})
            if "COUNT(*) FILTER" in sql.upper():
                owner, client_hash = params
                client = sum(
                    1
                    for o, c in runs
                    if o == owner or c == client_hash
                )
                return FakeResult({"total": len(runs), "client": client})
            if "INSERT INTO runs" in sql:
                runs.append((params[2], params[3]))
            return FakeResult(None)

    monkeypatch.setattr(db, "connect", lambda: FakeConn())
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake/db")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-unused")
    monkeypatch.setenv("RENDER", "1")

    with TestClient(create_app()) as client:
        for _ in range(8):
            client.cookies.clear()
            r = client.post(
                "/analyses",
                json={"snapshot": HASH, "question": QUESTION},
                headers={"X-Forwarded-For": "198.51.100.10, 10.0.0.2"},
            )
            assert r.status_code == 202

        # Spoofing a leftmost X-Forwarded-For entry must not evade the limit.
        client.cookies.clear()
        blocked = client.post(
            "/analyses",
            json={"snapshot": HASH, "question": QUESTION},
            headers={"X-Forwarded-For": "9.9.9.9, 198.51.100.10, 10.0.0.2"},
        )
        assert blocked.status_code == 429

        # A different visitor behind the same proxy still gets its own limit.
        client.cookies.clear()
        other = client.post(
            "/analyses",
            json={"snapshot": HASH, "question": QUESTION},
            headers={"X-Forwarded-For": "203.0.113.25, 10.0.0.2"},
        )
        assert other.status_code == 202

        # True-Client-IP takes precedence over X-Forwarded-For on Render.
        client.cookies.clear()
        blocked_true_ip = client.post(
            "/analyses",
            json={"snapshot": HASH, "question": QUESTION},
            headers={
                "True-Client-IP": "198.51.100.10",
                "X-Forwarded-For": "203.0.113.99, 10.0.0.2",
            },
        )
        assert blocked_true_ip.status_code == 429

    # Without RENDER/TRUST_PROXY, proxy headers must be ignored so direct callers cannot spoof.
    runs.clear()
    monkeypatch.delenv("RENDER", raising=False)
    with TestClient(create_app()) as client:
        for i in range(8):
            client.cookies.clear()
            r = client.post(
                "/analyses",
                json={"snapshot": HASH, "question": QUESTION},
                headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
            )
            assert r.status_code == 202
        client.cookies.clear()
        spoofed = client.post(
            "/analyses",
            json={"snapshot": HASH, "question": QUESTION},
            headers={"X-Forwarded-For": "198.51.100.99", "True-Client-IP": "198.51.100.99"},
        )
        assert spoofed.status_code == 429
