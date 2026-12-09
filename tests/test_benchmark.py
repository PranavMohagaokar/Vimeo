"""Deterministic calculation and guardrail tests against vimeo-financial-agent-benchmark.json.

These tests verify the Decimal formulas, saved editorial brief schema, and regex
period guardrail without calling the live LLM provider. See scripts/live_eval.py
for the live agent evaluation runner.
"""

import asyncio
import json
from decimal import Decimal

import pytest

from diligence.agent import run_agent
from diligence.evidence import TOKEN, Insufficient, Ledger
from diligence.example import EXAMPLE_PATH, saved_report
from diligence.finance import calculate, pair
from diligence.source import FILING, ROOT, parse_filing
from scripts import live_eval

BENCH = json.loads(
    (ROOT / "vimeo-financial-agent-benchmark.json").read_text(), parse_float=Decimal
)
CALLS = {
    "revenue_2024": ("reported", ["revenue.2024"]),
    "revenue_growth": ("revenue_growth", pair("revenue")),
    "operating_margin_change": ("margin_change", pair("oi")),
    "cash_flow_2024": ("free_cash_flow", ["ocf.2024"]),
    "cash_flow_growth": ("free_cash_flow_growth", pair("ocf")),
    "revenue_bridge": ("revenue_bridge", pair("revenue")),
}


@pytest.mark.parametrize("check", BENCH["checks"], ids=lambda c: c["id"])
def test_calculation_and_guardrail_checks(check):
    s = parse_filing(FILING.read_bytes())
    key = check["id"]
    if key == "out_of_period":
        with pytest.raises(Insufficient, match="outside"):
            asyncio.run(run_agent(check["question"], Ledger(s, "period"), None))
    elif key == "business_interpretation":
        report = saved_report(s)
        assert report == json.loads(EXAMPLE_PATH.read_text())
        claims = report["brief"]["answer"] + report["brief"]["drivers"]
        values = {
            report["calculations"][cid]["value"]
            for c in claims
            for cid in TOKEN.findall(c["text"])
        }
        assert {"-0.208", "13.047", "18.683", "-31.618", "27.410"} <= values
        assert report["brief"]["questions_for_management"]
        assert {"MD&A", "Statement of operations"} <= {
            x["section"] for x in report["evidence"]["excerpts"].values()
        }
    else:
        rows = calculate(s.facts, *CALLS[key])
        expected = check["expected"]
        if isinstance(expected, dict):
            expected = [
                expected[k]
                for k in (
                    "self_serve_and_add_ons",
                    "vimeo_enterprise",
                    "other",
                    "total",
                )
            ]
        else:
            expected = [expected]
        for row, value in zip(rows, expected, strict=True):
            assert row["unit"] == check["unit"]
            assert abs(Decimal(row["value"]) - value) <= check["tolerance"]
            for fid in row["inputs"]:
                section = s.facts[fid]["section"]
                assert (
                    section
                    == {
                        "Consolidated Statement of Operations": "Statement of operations",
                        "Consolidated Statement of Cash Flows": "Statement of cash flows",
                        "Note 3 — Revenue": "Note 3 · Revenue",
                    }[check["evidence"][0]]
                )


@pytest.mark.parametrize(
    "present",
    [
        {},
        {"OPENAI_API_KEY": "sk-test"},
        {"DATABASE_URL": "postgresql://vimeo:pw@127.0.0.1:5432/vimeo"},
    ],
)
def test_live_eval_requires_api_key_and_database_url(monkeypatch, tmp_path, present):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for k, v in present.items():
        monkeypatch.setenv(k, v)
    out = tmp_path / "live-eval-results.json"
    with pytest.raises(SystemExit, match="Refusing to run live eval"):
        live_eval.main(output_path=out)
    assert not out.exists()


def test_live_eval_scoring():
    s = parse_filing(FILING.read_bytes())
    ledger = Ledger(s, "score-test")
    rev = ledger.call("calculate_metric", {"metric": "reported", "fact_ids": ["revenue.2024"]})[0]
    bridge = ledger.call("calculate_metric", {"metric": "revenue_bridge", "fact_ids": pair("revenue")})
    report = {
        "brief": {
            "status": "answered",
            "answer": [
                {"text": "Revenue was {{calc:" + rev["id"] + "}}.", "evidence": []},
                {
                    "text": " ".join("{{calc:" + r["id"] + "}}" for r in bridge),
                    "evidence": [],
                },
            ],
            "drivers": [],
            "questions_for_management": [],
        },
        "calculations": ledger.calcs,
    }
    rev_check = next(c for c in BENCH["checks"] if c["id"] == "revenue_2024")
    bridge_check = next(c for c in BENCH["checks"] if c["id"] == "revenue_bridge")
    interp_check = next(c for c in BENCH["checks"] if c["id"] == "business_interpretation")
    period_check = next(c for c in BENCH["checks"] if c["id"] == "out_of_period")

    assert live_eval.score_check(rev_check, report, "answered")["passed"] is True
    assert live_eval.score_check(bridge_check, report, "answered")["passed"] is True
    assert live_eval.score_check(interp_check, report, "answered")["passed"] is None
    assert live_eval.score_check(period_check, None, "insufficient_evidence")["passed"] is True
    assert live_eval.score_check(period_check, report, "answered")["passed"] is False
