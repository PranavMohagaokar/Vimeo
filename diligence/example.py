"""Build the reviewed, editorial saved example using the same evidence boundary."""

import json

from .evidence import Ledger, package_report
from .finance import pair
from .source import FILING, ROOT, parse_filing

QUESTION = "Why did Vimeo’s operating income improve despite nearly flat revenue?"
EXAMPLE_PATH = ROOT / "data/saved-brief.json"


def saved_report(snapshot):
    ledger = Ledger(snapshot, "saved-vimeo-fy2024-v1")

    def figures(metric, ids):
        rows = ledger.call("calculate_metric", {"metric": metric, "fact_ids": ids})
        return {r["key"]: "{{calc:" + r["id"] + "}}" for r in rows}

    nums = {}
    for metric, ids in [
        ("reported", pair("oi")),
        ("operating_bridge", pair("oi")),
        ("change", pair("revenue")),
        ("change", pair("ga")),
        ("change", pair("marketing")),
        ("cash_comparison", pair("ocf")),
    ]:
        nums.update(figures(metric, ids))

    def cite(section, key, quote=None):
        rows = ledger.call("search_filing", {"section": section, "query": key})
        src = rows[0]
        return {"excerpt_id": src["id"], "quote": quote or src["text"]}

    ad = cite(
        "MD&A",
        "ad_spend",
        "we reduced underperforming spend and shifted to a more organic customer acquisition approach",
    )
    income_driver = cite(
        "MD&A", "oi_drivers", "decreases in advertising costs of $28.0 million"
    )
    ga = cite(
        "MD&A",
        "ga_turnover",
        "stock-based compensation expense driven by Board and executive turnover in 2023",
    )
    oi = cite("Statement of operations", "oi")
    revenue = cite("Statement of operations", "revenue")
    marketing = cite("Statement of operations", "marketing")
    admin = cite("Statement of operations", "ga")
    cash = cite(
        "MD&A",
        "cash_drivers",
        "partially offset by changes in working capital that used $10.0 million",
    )
    claims = {
        "status": "answered",
        "answer": [
            {
                "text": "Lower advertising spend lifted operating income.",
                "evidence": [ad, income_driver],
            },
            {
                "text": f"Operating income rose from {nums['oi.2023']} to {nums['oi.2024']} while revenue changed by just {nums['change.revenue']}.",
                "evidence": [oi, revenue],
            },
        ],
        "drivers": [
            {
                "text": f"The change in reported sales and marketing expense was {nums['change.marketing']} as Vimeo cut underperforming advertising.",
                "evidence": [marketing, ad],
            },
            {
                "text": f"General and administrative expense rose by {nums['change.ga']}, primarily because of stock-based compensation tied to turnover in the comparison year.",
                "evidence": [admin, ga],
            },
            {
                "text": f"Operating cash flow rose by {nums['change.ocf']} even as deferred revenue contributed {nums['cf_deferred.2024']} to cash flow.",
                "evidence": [
                    cash,
                    cite("Statement of cash flows", "ocf"),
                    cite("Statement of cash flows", "cf_deferred"),
                ],
            },
        ],
        "questions_for_management": [
            "How did acquisition cost and paid conversion change after the advertising cuts?",
            "What share of equity compensation should shareholders expect to recur?",
            "How do renewal rates, billing terms and collection timing differ across customer cohorts?",
        ],
    }
    return package_report(claims, ledger, "Reviewed saved example", "editorial-v1")


if __name__ == "__main__":
    report = saved_report(parse_filing(FILING.read_bytes()))
    EXAMPLE_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
