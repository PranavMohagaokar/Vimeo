"""Run-local read tools and publication boundary. No model-supplied SQL or expressions."""

import hashlib
import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .finance import FORMULAS, FORMULA_GUIDE, calculate, pair, tie_out
from .source import PARAGRAPHS, ROWS


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class FactQuery(Strict):
    metrics: list[str] = Field(
        max_length=32,
        description="Metric names to retrieve, or [] for all approved facts.",
    )


class Search(Strict):
    section: str = Field(max_length=65)
    query: str = Field(
        max_length=160,
        description="Words or a source ID. Empty string lists the section.",
    )


class Calculation(Strict):
    metric: Literal[*FORMULAS] = Field(
        description="Formula name from enum: reported, change, operating_bridge, sbc_only, cash_comparison, revenue_growth, margin_change, free_cash_flow, free_cash_flow_growth, or revenue_bridge."
    )
    fact_ids: list[str] = Field(min_length=1, max_length=54)


class EvidenceRef(Strict):
    excerpt_id: str = Field(min_length=1, max_length=40)
    quote: str = Field(min_length=8, max_length=900)


class Claim(Strict):
    text: str = Field(min_length=4, max_length=650)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=5)


class Draft(Strict):
    status: Literal["answered", "insufficient_evidence"]
    answer: list[Claim] = Field(max_length=4)
    drivers: list[Claim] = Field(max_length=8)
    questions_for_management: list[str] = Field(max_length=5)


SECTIONS = sorted(set(ROWS) | {v[0] for v in PARAGRAPHS.values()})
TOOLS = {
    "get_financial_facts": (
        FactQuery,
        "Read approved financial observations. Use [] to discover metric names.",
    ),
    "search_filing": (
        Search,
        "Get exact text for citations. Allowed sections: " + ", ".join(SECTIONS),
    ),
    "calculate_metric": (
        Calculation,
        """Calculate with approved IDs. reported wraps any facts; change takes
one metric's FY23 and FY24 IDs in order. operating_bridge and margin_change take oi.2023, oi.2024.
cash_comparison and free_cash_flow_growth take ocf.2023, ocf.2024. revenue_bridge and revenue_growth
take revenue.2023, revenue.2024. sbc_only takes oi IDs; free_cash_flow takes ocf IDs.
Composite formulas expand their anchors to the required source lines in the same snapshot.""",
    ),
}
TOKEN = re.compile(r"\{\{calc:(c[0-9a-f]{16})\}\}")
TRAILING_UNIT = re.compile(
    r"(\{\{calc:c[0-9a-f]{16}\}\})(?:\s*%|\s+(?:USD\s+millions?|million\s+dollars?|percentage\s+points?|percent|pp)\b)",
    re.IGNORECASE,
)
BARE_NUMBER = re.compile(
    r"\d|[$€£%‰]|\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
    r"sixty|seventy|eighty|ninety|hundred|thousand|million|billion|trillion|half|quarter|"
    r"double[d]?|triple[d]?|twice|dozen)\b",
    re.IGNORECASE,
)


class Insufficient(ValueError):
    pass


class Ledger:
    def __init__(self, snapshot, run_id):
        self.snapshot = snapshot
        self.run_id = str(run_id)
        self.calcs = {}
        self.excerpts = {}
        self.transcript = []

    def scoped_id(self, prefix, key):
        data = f"{self.run_id}/{self.snapshot.hash}/{key}".encode()
        return prefix + hashlib.sha256(data).hexdigest()[:16]

    def compute(self, metric, ids):
        rows = calculate(self.snapshot.facts, metric, ids)
        for row in rows:
            cid = self.scoped_id("c", row["key"])
            row["id"] = cid
            self.calcs[cid] = row
        return rows

    def _used_fact_ids(self) -> set[str]:
        return {fid for r in self.calcs.values() for fid in r["inputs"]}

    def attach_fact_excerpts(self) -> list[dict]:
        """Attach the statement-row excerpt for every fact used in calculations."""
        attached = []
        seen_sources = set()
        for fid in sorted(self._used_fact_ids()):
            source_key = self.snapshot.facts[fid]["source"]
            if source_key in seen_sources:
                continue
            seen_sources.add(source_key)
            src = self.snapshot.excerpts.get(source_key)
            if not src:
                continue
            eid = self.scoped_id("e", src["id"])
            if eid not in self.excerpts:
                self.excerpts[eid] = dict(src, id=eid)
            attached.append(
                {k: self.excerpts[eid][k] for k in ("id", "text", "section", "location")}
            )
        return attached

    def call(self, name, args):
        if len(self.transcript) >= 18:
            raise Insufficient("Tool-call limit reached")
        if name not in TOOLS:
            msg = f"Unknown tool {name!r}. Valid tools: {', '.join(TOOLS)}. {FORMULA_GUIDE}"
            self.transcript.append({"tool": name, "args": args, "error": msg})
            raise Insufficient(msg)
        entry = {"tool": name, "args": args}
        self.transcript.append(entry)
        try:
            q = TOOLS[name][0].model_validate(args)
            if name == "get_financial_facts":
                facts = self.snapshot.facts.values()
                if set(q.metrics) - {f["metric"] for f in facts}:
                    raise ValueError("Unknown metric name")
                out = [
                    {
                        k: f[k]
                        for k in (
                            "id",
                            "value",
                            "unit",
                            "start",
                            "end",
                            "section",
                            "source",
                        )
                    }
                    for f in facts
                    if not q.metrics or f["metric"] in q.metrics
                ]
            elif name == "search_filing":
                if q.section not in SECTIONS:
                    raise ValueError("Unknown filing section")
                candidates = [
                    s
                    for s in self.snapshot.excerpts.values()
                    if s["section"] == q.section
                ]
                words = set(re.findall(r"\w+", q.query.lower()))
                ranked = []
                for s in candidates:
                    haystack = set(
                        re.findall(r"\w+", (s["id"] + " " + s["text"]).lower())
                    )
                    score = len(words & haystack) + 10 * (s["id"] == q.query)
                    if score or not words:
                        ranked.append((score, s))
                out = []
                for _, s in sorted(ranked, key=lambda x: (-x[0], x[1]["id"]))[:8]:
                    eid = self.scoped_id("e", s["id"])
                    self.excerpts[eid] = dict(s, id=eid)
                    out.append(
                        {
                            k: self.excerpts[eid][k]
                            for k in ("id", "text", "section", "location")
                        }
                    )
            else:
                out = self.compute(q.metric, q.fact_ids)
        except (ValueError, KeyError) as err:
            text = str(err)
            if FORMULA_GUIDE not in text:
                text = f"{text}. {FORMULA_GUIDE}"
            entry["error"] = text[:900]
            raise Insufficient(entry["error"]) from err
        entry["result"] = out
        return out


def format_calculation(row: dict) -> str:
    """Format a calculation row as a rounded value with its unit once."""
    val = Decimal(row["value"])
    unit = row["unit"]
    if unit == "USD millions":
        sign = "-" if val < 0 else ""
        return f"{sign}${abs(val):.3f}M"
    if unit == "percent":
        return f"{val:.2f}%"
    return f"{val:.2f} {unit}"


def render_prose(text: str, calculations: dict) -> str:
    """Replace {{calc:ID}} placeholders with rounded values and strip duplicate units."""
    cleaned = TRAILING_UNIT.sub(r"\1", text)

    def replace(match):
        cid = match.group(1)
        row = calculations.get(cid)
        return format_calculation(row) if row else match.group(0)

    return TOKEN.sub(replace, cleaned)


def _check_prose(text, ledger):
    for cid in TOKEN.findall(text):
        if cid not in ledger.calcs:
            raise Insufficient("Unknown calculation reference")
    rest = TOKEN.sub("", text)
    if (
        any(c in rest for c in "{}")
        or BARE_NUMBER.search(rest)
        or any(c.isnumeric() for c in rest)
    ):
        raise Insufficient("Unverified number or placeholder")
    if any(c in rest for c in ('"', "“", "”")):
        raise Insufficient("Direct quotes belong in source evidence")


def verify(payload, ledger):
    try:
        draft = Draft.model_validate(payload)
    except ValidationError as err:
        raise Insufficient("Missing or malformed evidence") from err
    if draft.status == "insufficient_evidence" or not draft.answer:
        raise Insufficient("Insufficient evidence.")
    for claim in [*draft.answer, *draft.drivers]:
        claim.text = TRAILING_UNIT.sub(r"\1", claim.text)
        _check_prose(claim.text, ledger)
        if re.search(r"[.!?]\s+\S", claim.text):
            raise Insufficient("Split claims into individually cited sentences")
        for ref in claim.evidence:
            source = ledger.excerpts.get(ref.excerpt_id)
            if not source or ref.quote not in source["text"] or not ref.quote.strip():
                raise Insufficient("Quote absent from retrieved filing excerpt")
            # Return the filing's text for the citation, never a model-rendered quotation.
            pos = source["text"].index(ref.quote)
            ref.quote = source["text"][pos : pos + len(ref.quote)]
    clean_questions = []
    for q in draft.questions_for_management:
        q = TRAILING_UNIT.sub(r"\1", q)
        _check_prose(q, ledger)
        if not re.fullmatch(
            r"(?:How|What|Which|When|Why|Could|Can|Would|Will|Do|Does|Are|Is)\b[^.!?]+\?",
            q,
            re.IGNORECASE,
        ):
            raise Insufficient("Expected a clearly labeled management question")
        clean_questions.append(q)
    draft.questions_for_management = clean_questions
    return draft.model_dump()


def package_report(payload, ledger, model, prompt_version):
    brief = verify(payload, ledger)
    # Filing schedules are deterministic exhibits, added only after verifying the model's own evidence.
    f = ledger.snapshot.facts
    tie_out(f)
    exhibits = {}
    schedules = [
        ("operating_bridge", pair("oi")),
        ("reported", pair("oi")),
        ("sbc_only", pair("oi")),
        ("cash_comparison", pair("ocf")),
        ("change", pair("marketing")),
        ("change", pair("ga")),
    ]
    for metric, ids in schedules:
        for r in ledger.compute(metric, ids):
            exhibits[r["key"]] = r["id"]
    brief["exhibits"] = exhibits
    used = {fid for r in ledger.calcs.values() for fid in r["inputs"]}
    return {
        "brief": brief,
        "calculations": ledger.calcs,
        "model": model,
        "prompt_version": prompt_version,
        "snapshot": ledger.snapshot.hash,
        "evidence": {
            "facts": {i: f[i] for i in sorted(used)},
            "excerpts": ledger.excerpts,
        },
    }
