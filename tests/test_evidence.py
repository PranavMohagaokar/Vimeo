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
    with pytest.raises(Insufficient):
        case[0].call(name, args)
