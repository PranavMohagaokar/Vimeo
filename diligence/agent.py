import asyncio
import json
import re

from .evidence import TOKEN, Insufficient, Ledger, package_report
from .provider import PROMPT_VERSION, SYSTEM, wire_upper_bound


def _attach_missing_calc_evidence(draft: dict, ledger: Ledger) -> None:
    """When a claim references {{calc:ID}} with no evidence yet, attach its statement-row excerpt."""
    if any(t["tool"] == "search_filing" for t in ledger.transcript):
        return
    for section in ("answer", "drivers"):
        for claim in draft.get(section) or []:
            if not isinstance(claim, dict) or claim.get("evidence"):
                continue
            refs = []
            seen = set()
            for cid in TOKEN.findall(claim.get("text") or ""):
                row = ledger.calcs.get(cid)
                if not row:
                    continue
                for fid in row["inputs"]:
                    source_key = ledger.snapshot.facts[fid]["source"]
                    eid = ledger.scoped_id("e", source_key)
                    if eid in ledger.excerpts and eid not in seen:
                        seen.add(eid)
                        src = ledger.excerpts[eid]
                        refs.append({"excerpt_id": eid, "quote": src["text"]})
            if refs:
                claim["evidence"] = refs[:5]


async def run_agent(question, ledger: Ledger, provider, record=lambda transcript: None):
    years = re.findall(r"\b(?:FY\s*)?((?:19|20)\d{2})\b", question, re.IGNORECASE)
    short_years = re.findall(r"\bFY\s*['’]?(\d{2})\b", question, re.IGNORECASE)
    if set(years) - {"2023", "2024"} or set(short_years) - {"23", "24"}:
        raise Insufficient("Requested period is outside the approved filing scope")
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": question},
    ]
    spent = 0
    tool_errors = 0
    async with asyncio.timeout(120):
        for _ in range(10):
            limit = min(2200, 96000 - spent - wire_upper_bound(messages))
            if limit < 128:
                raise Insufficient("Run token limit reached")
            msg, tokens = await provider.turn(messages, limit)
            spent += tokens
            messages.append(msg)
            calls = msg.get("tool_calls") or []
            if not calls:
                ledger.attach_fact_excerpts()
                if getattr(provider, "two_step_json", False):
                    final_limit = min(2200, max(512, 96000 - spent))
                    msg, final_tokens = await provider.finalize(
                        question, ledger, msg.get("content"), final_limit
                    )
                    spent += final_tokens
                try:
                    draft = json.loads(msg.get("content") or "")
                except ValueError as err:
                    raise Insufficient("Invalid final JSON") from err
                if isinstance(draft, dict):
                    _attach_missing_calc_evidence(draft, ledger)
                return package_report(draft, ledger, provider.name, PROMPT_VERSION)
            for call in calls:
                fn = call["function"]
                before = len(ledger.transcript)
                try:
                    result = ledger.call(fn["name"], json.loads(fn["arguments"]))
                except ValueError as err:
                    if str(err) == "Tool-call limit reached":
                        raise
                    tool_errors += 1
                    if tool_errors > 3:
                        raise Insufficient("Invalid tool request") from err
                    detail = (
                        ledger.transcript[-1].get("error")
                        if len(ledger.transcript) > before
                        else None
                    ) or str(err)
                    content = json.dumps({"error": detail}, ensure_ascii=False)
                else:
                    content = json.dumps(
                        result, separators=(",", ":"), ensure_ascii=False
                    )
                finally:
                    record(ledger.transcript)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": content,
                    }
                )
    raise Insufficient("Run turn limit reached")
