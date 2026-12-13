import pytest

from diligence.evidence import Insufficient, Ledger, verify
from diligence.source import FILING, parse_filing


@pytest.fixture
def case():
    ledger = Ledger(parse_filing(FILING.read_bytes()), "run-a")
    row = ledger.call(
        "calculate_metric", {"metric": "reported", "fact_ids": ["oi.2024"]}
    )[0]
    source = ledger.call(
        "search_filing", {"section": "Statement of operations", "query": "oi"}
    )[0]
    claim = {
        "text": "Operating income was {{calc:" + row["id"] + "}}.",
        "evidence": [{"excerpt_id": source["id"], "quote": source["text"]}],
    }
    return ledger, {
        "status": "answered",
        "answer": [claim],
        "drivers": [],
        "questions_for_management": [],
    }


@pytest.mark.parametrize(
    "bad",
    [
        "No evidence",
        "18.683",
        "twenty million",
        "{{fact:oi.2024}}",
        "{{calc:cdeadbeefdeadbeef}}",
        "{{calc:unknown}}",
        "⅓",
    ],
)
def test_unverified_claims(case, bad):
    ledger, draft = case
    if bad == "No evidence":
        draft["answer"][0]["evidence"] = []
    else:
        draft["answer"][0]["text"] = "Operating income was " + bad
    with pytest.raises(Insufficient):
        verify(draft, ledger)


@pytest.mark.parametrize(
    "field,bad", [("quote", "invented quotation"), ("excerpt_id", "wrong-run")]
)
def test_invalid_quote(case, field, bad):
    ledger, draft = case
    draft["answer"][0]["evidence"][0][field] = bad
    with pytest.raises(Insufficient):
        verify(draft, ledger)


def test_scoped_ids_and_management_questions(case):
    ledger, draft = case
    assert verify(draft, ledger)
    other = Ledger(ledger.snapshot, "run-b")
    other.call("calculate_metric", {"metric": "reported", "fact_ids": ["oi.2024"]})
    with pytest.raises(Insufficient):
        verify(draft, other)
    draft["questions_for_management"] = ["Demand increased."]
    with pytest.raises(Insufficient):
        verify(draft, ledger)


@pytest.mark.parametrize(
    "name,args",
    [
        ("query_sql", {}),
        ("search_filing", {"section": "unapproved", "query": "profit"}),
        (
            "calculate_metric",
            {"metric": "change", "fact_ids": ["oi.2023", "marketing.2024"]},
        ),
        ("get_financial_facts", {"metrics": [], "snapshot": "other"}),
    ],
)
def test_tool_validation(case, name, args):
    with pytest.raises(Insufficient) as exc:
        case[0].call(name, args)
    msg = str(exc.value)
    assert "Valid formulas:" in msg and "Expected fact_ids" in msg


def test_agent_retries_tool_errors_up_to_cap():
    import asyncio
    import json
    from diligence.agent import run_agent

    snapshot = parse_filing(FILING.read_bytes())

    class RecoveringProvider:
        name = "recovering-test-double"

        def __init__(self, fail_times):
            self.fail_times = fail_times
            self.step = 0

        async def turn(self, messages, output_limit):
            self.step += 1
            if self.step <= self.fail_times:
                return {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"bad-{self.step}",
                            "type": "function",
                            "function": {
                                "name": "calculate_metric",
                                "arguments": json.dumps(
                                    {"metric": "change", "fact_ids": ["oi.2023", "marketing.2024"]}
                                ),
                            },
                        }
                    ],
                }, 20
            if self.step == self.fail_times + 1:
                tool_msgs = [m for m in messages if m["role"] == "tool"]
                assert len(tool_msgs) == self.fail_times
                assert all("error" in json.loads(m["content"]) for m in tool_msgs)
                return {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "ok-calc",
                            "type": "function",
                            "function": {
                                "name": "calculate_metric",
                                "arguments": json.dumps(
                                    {"metric": "reported", "fact_ids": ["oi.2024"]}
                                ),
                            },
                        },
                        {
                            "id": "ok-search",
                            "type": "function",
                            "function": {
                                "name": "search_filing",
                                "arguments": json.dumps(
                                    {"section": "Statement of operations", "query": "oi"}
                                ),
                            },
                        },
                    ],
                }, 20
            tools = [m for m in messages if m["role"] == "tool"]
            calc_id = json.loads(tools[-2]["content"])[0]["id"]
            src = json.loads(tools[-1]["content"])[0]
            return {
                "role": "assistant",
                "content": json.dumps(
                    {
                        "status": "answered",
                        "answer": [
                            {
                                "text": f"Operating income was {{{{calc:{calc_id}}}}}.",
                                "evidence": [{"excerpt_id": src["id"], "quote": src["text"]}],
                            }
                        ],
                        "drivers": [],
                        "questions_for_management": [],
                    }
                ),
            }, 30

    report = asyncio.run(
        run_agent("What was FY2024 operating income?", Ledger(snapshot, "retry-ok"), RecoveringProvider(3))
    )
    assert report["brief"]["status"] == "answered"

    with pytest.raises(Insufficient):
        asyncio.run(
            run_agent("What was FY2024 operating income?", Ledger(snapshot, "retry-fail"), RecoveringProvider(4))
        )


def test_calculate_metric_schema_exposes_formula_enum_and_prompt_docs():
    from diligence.evidence import TOOLS
    from diligence.provider import SYSTEM

    schema = TOOLS["calculate_metric"][0].model_json_schema()
    enum = set(schema["properties"]["metric"]["enum"])
    expected = {
        "reported",
        "change",
        "operating_bridge",
        "sbc_only",
        "cash_comparison",
        "revenue_growth",
        "margin_change",
        "free_cash_flow",
        "free_cash_flow_growth",
        "revenue_bridge",
    }
    assert expected <= enum
    for name in expected:
        assert f"- {name}:" in SYSTEM


def test_agent_attaches_statement_row_excerpts_when_search_skipped():
    import asyncio
    import json
    from diligence.agent import run_agent

    snapshot = parse_filing(FILING.read_bytes())

    class NoSearchProvider:
        name = "no-search-test-double"

        async def turn(self, messages, output_limit):
            tools = [m for m in messages if m["role"] == "tool"]
            if not tools:
                return {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "calc-rev",
                            "type": "function",
                            "function": {
                                "name": "calculate_metric",
                                "arguments": json.dumps(
                                    {"metric": "reported", "fact_ids": ["revenue.2024"]}
                                ),
                            },
                        }
                    ],
                }, 20
            cid = json.loads(tools[0]["content"])[0]["id"]
            return {
                "role": "assistant",
                "content": json.dumps(
                    {
                        "status": "answered",
                        "answer": [
                            {"text": f"Revenue was {{{{calc:{cid}}}}}.", "evidence": []}
                        ],
                        "drivers": [],
                        "questions_for_management": [],
                    }
                ),
            }, 25

    report = asyncio.run(
        run_agent("What was FY2024 revenue?", Ledger(snapshot, "no-search"), NoSearchProvider())
    )
    assert report["brief"]["status"] == "answered"
    assert report["brief"]["answer"][0]["evidence"][0]["quote"] == snapshot.excerpts["revenue"]["text"]

    # Invented quotes still fail strict verification even when statement excerpts are attached.
    class BadQuoteProvider(NoSearchProvider):
        async def turn(self, messages, output_limit):
            msg, tok = await super().turn(messages, output_limit)
            if msg.get("content"):
                payload = json.loads(msg["content"])
                eid = Ledger(snapshot, "bad-quote").scoped_id("e", "revenue")
                payload["answer"][0]["evidence"] = [
                    {"excerpt_id": eid, "quote": "Revenue was 999 million"}
                ]
                msg["content"] = json.dumps(payload)
            return msg, tok

    with pytest.raises(Insufficient, match="Quote absent"):
        asyncio.run(
            run_agent("What was FY2024 revenue?", Ledger(snapshot, "bad-quote"), BadQuoteProvider())
        )


def test_render_prose_and_verify_strip_duplicate_units():
    from diligence.evidence import render_prose

    snapshot = parse_filing(FILING.read_bytes())
    ledger = Ledger(snapshot, "format-test")
    margin = ledger.call("calculate_metric", {"metric": "margin_change", "fact_ids": ["oi.2023", "oi.2024"]})[0]
    rev_g = ledger.call("calculate_metric", {"metric": "revenue_growth", "fact_ids": ["revenue.2023", "revenue.2024"]})[0]
    src = ledger.call("search_filing", {"section": "Statement of operations", "query": "oi"})[0]

    draft = {
        "status": "answered",
        "answer": [
            {
                "text": f"Operating margin increased by {{{{calc:{margin['id']}}}}} percentage points.",
                "evidence": [{"excerpt_id": src["id"], "quote": src["text"]}],
            },
            {
                "text": f"Revenue changed by {{{{calc:{rev_g['id']}}}}}%.",
                "evidence": [{"excerpt_id": src["id"], "quote": src["text"]}],
            },
        ],
        "drivers": [],
        "questions_for_management": [
            f"Can the {{{{calc:{margin['id']}}}}} pp gain recur?"
        ],
    }
    verified = verify(draft, ledger)
    assert verified["answer"][0]["text"] == f"Operating margin increased by {{{{calc:{margin['id']}}}}}."
    assert verified["answer"][1]["text"] == f"Revenue changed by {{{{calc:{rev_g['id']}}}}}."
    assert verified["questions_for_management"][0] == f"Can the {{{{calc:{margin['id']}}}}} gain recur?"
    assert (
        render_prose(verified["answer"][0]["text"], ledger.calcs)
        == "Operating margin increased by 1.35 percentage points."
    )
    assert (
        render_prose(verified["answer"][1]["text"], ledger.calcs)
        == "Revenue changed by -0.05%."
    )
