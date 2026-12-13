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
    for key in ("OPENAI_API_KEY", "GROQ_API_KEY", "XAI_API_KEY", "LLM_API_KEY", "LLM_PROVIDER", "DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)
    for k, v in present.items():
        monkeypatch.setenv(k, v)
    out = tmp_path / "live-eval-results.json"
    with pytest.raises(SystemExit, match="Refusing to run live eval"):
        live_eval.main(output_path=out)
    assert not out.exists()


def test_provider_config_supports_openai_groq_and_xai(monkeypatch):
    from diligence.provider import has_provider_credentials, provider_config

    for key in ("OPENAI_API_KEY", "GROQ_API_KEY", "XAI_API_KEY", "LLM_API_KEY", "LLM_PROVIDER", "LLM_MODEL"):
        monkeypatch.delenv(key, raising=False)
    assert not has_provider_credentials()

    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    cfg = provider_config()
    assert cfg["provider"] == "groq"
    assert cfg["model"] == "openai/gpt-oss-120b"
    assert has_provider_credentials()

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_PROVIDER", "xai")
    monkeypatch.setenv("XAI_API_KEY", "xai-test")
    cfg_xai = provider_config()
    assert cfg_xai["provider"] == "xai"
    assert cfg_xai["api_key"] == "xai-test"


def test_groq_provider_separates_tools_and_json_schema(monkeypatch):
    import httpx
    from diligence.provider import OpenAIProvider

    for key in ("OPENAI_API_KEY", "GROQ_API_KEY", "XAI_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")

    snapshot = parse_filing(FILING.read_bytes())
    ledger = Ledger(snapshot, "groq-two-step")
    sent = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers, json):
            sent.append(json)
            req = httpx.Request("POST", url)
            if len(sent) == 1:
                body = {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "type": "function",
                                        "function": {
                                            "name": "calculate_metric",
                                            "arguments": '{"metric":"reported","fact_ids":["revenue.2024"]}',
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"total_tokens": 30},
                }
            elif len(sent) == 2:
                body = {
                    "choices": [{"message": {"role": "assistant", "content": "Revenue is ready."}}],
                    "usage": {"total_tokens": 20},
                }
            else:
                # Finalize receives the attached statement-row excerpt and calc ID
                ctx = sent[-1]["messages"][-1]["content"]
                cid = next(iter(ledger.calcs))
                eid = next(iter(ledger.excerpts))
                quote = ledger.excerpts[eid]["text"]
                assert cid in ctx and eid in ctx
                valid_draft = {
                    "status": "answered",
                    "answer": [
                        {
                            "text": f"Revenue was {{{{calc:{cid}}}}}.",
                            "evidence": [{"excerpt_id": eid, "quote": quote}],
                        }
                    ],
                    "drivers": [],
                    "questions_for_management": [],
                }
                import json as _json

                body = {
                    "choices": [{"message": {"role": "assistant", "content": _json.dumps(valid_draft)}}],
                    "usage": {"total_tokens": 40},
                }
            return httpx.Response(200, request=req, json=body)

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    report = asyncio.run(
        run_agent("What was FY2024 revenue?", ledger, OpenAIProvider())
    )
    assert report["brief"]["status"] == "answered"
    assert len(sent) == 3
    assert "tools" in sent[0] and sent[0]["tool_choice"] == "auto"
    assert "response_format" not in sent[0] and sent[0]["reasoning_effort"] == "low"
    assert "tools" in sent[1] and "response_format" not in sent[1]
    assert "response_format" in sent[2] and "tools" not in sent[2]
    assert sent[2]["reasoning_effort"] == "low"


def test_openai_provider_keeps_tools_and_json_schema_together(monkeypatch):
    import httpx
    from diligence.provider import OpenAIProvider

    for key in ("OPENAI_API_KEY", "GROQ_API_KEY", "XAI_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")

    sent = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers, json):
            sent.append(json)
            req = httpx.Request("POST", url)
            return httpx.Response(
                200,
                request=req,
                json={"choices": [{"message": {"role": "assistant", "content": "{}"}}], "usage": {"total_tokens": 10}},
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    prov = OpenAIProvider()
    assert prov.two_step_json is False
    asyncio.run(prov.turn([{"role": "user", "content": "hi"}], 200))
    assert "tools" in sent[0] and "response_format" in sent[0]
    assert "reasoning_effort" not in sent[0]


def test_evaluate_all_reports_latency_seconds():
    s = parse_filing(FILING.read_bytes())
    period_check = next(c for c in BENCH["checks"] if c["id"] == "out_of_period")
    results = asyncio.run(live_eval.evaluate_all(s, None, [period_check]))
    assert len(results) == 1
    assert results[0]["evaluation_type"] == "guardrail (no model call)"
    assert isinstance(results[0]["latency_seconds"], float)
    assert results[0]["latency_seconds"] >= 0.0


def test_summarize_results_separates_guardrail_from_model_scores():
    sample = [
        {"id": "a", "evaluation_type": "model_agent", "passed": True},
        {"id": "b", "evaluation_type": "model_agent", "passed": False},
        {"id": "c", "evaluation_type": "model_agent", "passed": None},
        {"id": "out_of_period", "evaluation_type": "guardrail (no model call)", "passed": True},
    ]
    summary = live_eval.summarize_results(sample)
    assert summary["model_involving"] == {
        "auto_passed": 1,
        "auto_failed": 1,
        "auto_total": 2,
        "manual_review": 1,
        "total": 3,
    }
    assert summary["guardrail_no_model_call"] == {"passed": 1, "total": 1}
    assert summary["overall_auto_scored"] == {"passed": 2, "total": 3}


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
