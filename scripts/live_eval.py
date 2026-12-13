"""Run the benchmark questions against the live agent, PostgreSQL snapshot, and LLM provider.

Usage:
    OPENAI_API_KEY=... DATABASE_URL=... python -m scripts.live_eval
    GROQ_API_KEY=...   DATABASE_URL=... python -m scripts.live_eval
    XAI_API_KEY=...    DATABASE_URL=... python -m scripts.live_eval
"""

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from diligence import db
from diligence.agent import run_agent
from diligence.evidence import TOKEN, Insufficient, Ledger, render_prose
from diligence.provider import (
    PROMPT_VERSION,
    OpenAIProvider,
    has_provider_credentials,
    provider_config,
)
from diligence.source import HASH, ROOT

BENCHMARK_PATH = ROOT / "vimeo-financial-agent-benchmark.json"
OUTPUT_PATH = ROOT / "docs" / "live-eval-results.json"


def _render_text(text: str, calculations: dict) -> str:
    return render_prose(text, calculations)


def _referenced_calcs(report: dict) -> list[dict]:
    brief = report["brief"]
    claims = brief.get("answer", []) + brief.get("drivers", [])
    seen = []
    for claim in claims:
        for cid in TOKEN.findall(claim["text"]):
            if cid in report["calculations"] and cid not in seen:
                seen.append(cid)
    return [report["calculations"][cid] for cid in seen]


def score_check(check: dict, report: dict | None, status: str) -> dict:
    """Score one benchmark item against its expected outcome without fabricating results."""
    if check.get("expected_status") == "insufficient_evidence":
        passed = status == "insufficient_evidence"
        return {
            "passed": passed,
            "evaluation_type": "guardrail (no model call)",
            "reason": f"Observed status={status!r}",
        }

    if status != "answered" or report is None:
        return {"passed": False, "reason": f"Expected answered report, got status={status!r}"}

    if "expected" not in check:
        return {
            "passed": None,
            "reason": "Qualitative interpretation requires human review against required_points.",
            "required_points": check.get("required_points", []),
        }

    calcs = _referenced_calcs(report)
    unit = check["unit"]
    tol = Decimal(str(check["tolerance"]))
    expected = check["expected"]

    def matches(val: Decimal) -> list[dict]:
        return [
            row
            for row in calcs
            if row["unit"] == unit and abs(Decimal(row["value"]) - val) <= tol
        ]

    if isinstance(expected, dict):
        matched = {}
        missing = []
        for name, target in expected.items():
            hits = matches(Decimal(str(target)))
            if hits:
                matched[name] = {"value": hits[0]["value"], "unit": hits[0]["unit"]}
            else:
                missing.append(name)
        return {
            "passed": not missing,
            "matched": matched,
            "missing": missing,
        }

    hits = matches(Decimal(str(expected)))
    return {
        "passed": bool(hits),
        "matched": [{"value": h["value"], "unit": h["unit"]} for h in hits],
        "expected": str(expected),
        "tolerance": str(tol),
        "unit": unit,
    }


async def evaluate_all(snapshot, provider, checks: list[dict]) -> list[dict]:
    results = []
    total = len(checks)
    for idx, check in enumerate(checks, start=1):
        print(f"[{idx}/{total}] {check['id']}...", end=" ", flush=True)
        ledger = Ledger(snapshot, f"live-eval-{check['id']}")
        report = None
        error = None
        started = time.monotonic()
        try:
            report = await run_agent(check["question"], ledger, provider)
            status = report["brief"]["status"]
        except Insufficient as err:
            status = "insufficient_evidence"
            error = str(err)
        except Exception as err:
            status = "failed"
            error = f"{type(err).__name__}: {err}"
        latency_seconds = round(time.monotonic() - started, 3)

        scoring = score_check(check, report, status)
        eval_type = (
            "guardrail (no model call)"
            if check.get("expected_status") == "insufficient_evidence"
            else "model_agent"
        )
        print(f"status={status} passed={scoring['passed']} ({latency_seconds:.2f}s)", flush=True)
        answer_text = (
            [_render_text(c["text"], report["calculations"]) for c in report["brief"]["answer"]]
            if report
            else []
        )
        drivers_text = (
            [_render_text(c["text"], report["calculations"]) for c in report["brief"]["drivers"]]
            if report
            else []
        )
        results.append(
            {
                "id": check["id"],
                "question": check["question"],
                "evaluation_type": eval_type,
                "status": status,
                "passed": scoring["passed"],
                "latency_seconds": latency_seconds,
                "scoring": scoring,
                "answer": answer_text,
                "drivers": drivers_text,
                "questions_for_management": (
                    report["brief"]["questions_for_management"] if report else []
                ),
                "tool_transcript": ledger.transcript,
                "error": error,
            }
        )
    return results


def summarize_results(results: list[dict]) -> dict:
    guardrail = [
        r for r in results if r.get("evaluation_type") == "guardrail (no model call)"
    ]
    model = [
        r for r in results if r.get("evaluation_type") != "guardrail (no model call)"
    ]
    model_auto = [r for r in model if r["passed"] is not None]
    model_manual = [r for r in model if r["passed"] is None]
    return {
        "model_involving": {
            "auto_passed": sum(1 for r in model_auto if r["passed"] is True),
            "auto_failed": sum(1 for r in model_auto if r["passed"] is False),
            "auto_total": len(model_auto),
            "manual_review": len(model_manual),
            "total": len(model),
        },
        "guardrail_no_model_call": {
            "passed": sum(1 for r in guardrail if r["passed"] is True),
            "total": len(guardrail),
        },
        "overall_auto_scored": {
            "passed": sum(1 for r in results if r["passed"] is True),
            "total": sum(1 for r in results if r["passed"] is not None),
        },
    }


def main(output_path: Path = OUTPUT_PATH):
    missing = []
    if not has_provider_credentials():
        missing.append("OPENAI_API_KEY (or GROQ_API_KEY / XAI_API_KEY)")
    if not os.getenv("DATABASE_URL"):
        missing.append("DATABASE_URL")
    if missing:
        raise SystemExit(
            "Refusing to run live eval: missing required environment variable(s): "
            + ", ".join(missing)
        )

    bench = json.loads(BENCHMARK_PATH.read_text(), parse_float=Decimal)
    with db.connect() as conn:
        snapshot = db.load(conn, HASH)

    cfg = provider_config()
    provider = OpenAIProvider()
    results = asyncio.run(evaluate_all(snapshot, provider, bench["checks"]))
    summary = summarize_results(results)
    payload = {
        "benchmark": bench["title"],
        "snapshot": HASH,
        "provider": cfg["provider"],
        "model": provider.name,
        "prompt_version": PROMPT_VERSION,
        "ran_at_utc": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "results": results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    m = summary["model_involving"]
    g = summary["guardrail_no_model_call"]
    print(
        f"Wrote {len(results)} evaluation results to {output_path} "
        f"(model-involving: {m['auto_passed']}/{m['auto_total']} auto-scored, {m['manual_review']} manual; "
        f"guardrail no-model: {g['passed']}/{g['total']})"
    )


if __name__ == "__main__":
    main()
