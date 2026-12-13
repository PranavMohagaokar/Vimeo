"""All amounts are exact Decimal USD millions unless explicitly identified."""

from decimal import Decimal

from .source import YEARS


def tie_out(facts):
    """Raise before any approved rows can be published."""
    checks = {}
    for year in YEARS:

        def value(metric, year=year):
            return Decimal(facts[f"{metric}.{year}"]["value"])

        differences = {
            "earnings": value("net_income") - value("cf_net_income"),
            "cash": value("cash") + value("restricted_cash") - value("ending_cash"),
        }
        for name, difference in differences.items():
            if difference != 0:
                raise ValueError(
                    f"{year} {name} tie-out failed by {difference} USD millions"
                )
        sbc = sum(value("sbc_" + k) for k in ALLOCATED)
        if sbc != value("sbc"):
            raise ValueError(f"{year} SBC allocations do not reconcile")
        if value("revenue") - sum(map(value, EXPENSES)) != value("oi"):
            raise ValueError(f"{year} operating expenses do not reconcile")
        if (
            not sum(map(value, ("self_serve", "enterprise", "other")))
            == value("note_revenue")
            == value("revenue")
        ):
            raise ValueError(f"{year} revenue categories do not reconcile")
        checks[year] = differences
    calculate(facts, "operating_bridge", pair("oi"))
    return checks


EXPENSES = {
    "cost": "Cost of revenue",
    "rd": "Research & development",
    "marketing": "Sales & marketing",
    "ga": "General & administrative",
    "depreciation": "Depreciation",
    "amortization": "Amortization",
}
ALLOCATED = ("cost", "rd", "marketing", "ga")
FORMULAS = (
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
)
FORMULA_GUIDE = (
    "Valid formulas: "
    + ", ".join(FORMULAS)
    + ". Expected fact_ids (metric.year): "
    + "reported=any valid IDs; "
    + "change=[metric.2023, metric.2024]; "
    + "operating_bridge/margin_change=[oi.2023, oi.2024]; "
    + "sbc_only=oi IDs; "
    + "free_cash_flow=ocf IDs or ocf+capex IDs; "
    + "cash_comparison/free_cash_flow_growth=[ocf.2023, ocf.2024]; "
    + "revenue_bridge/revenue_growth=[revenue.2023, revenue.2024]."
)


def pair(metric):
    return [f"{metric}.{y}" for y in YEARS]


def calculate(facts, metric, fact_ids):
    """Expand named formulas from validated anchors, in this filing only."""
    if metric not in FORMULAS or not fact_ids or any(i not in facts for i in fact_ids):
        raise ValueError(f"Unknown metric or fact ID. {FORMULA_GUIDE}")
    rows = []

    def val(fid):
        return Decimal(facts[fid]["value"])

    def result(key, label, inputs, formula, value, unit="USD millions"):
        rows.append(
            {
                "key": key,
                "label": label,
                "inputs": inputs,
                "formula": formula,
                "value": str(value),
                "unit": unit,
                "sources": list(dict.fromkeys(facts[i]["source"] for i in inputs)),
            }
        )

    def linear(key, label, positive, negative=()):
        inputs = [*positive, *negative]
        formula = " + ".join(positive) + "".join(f" − {i}" for i in negative)
        value = sum(map(val, positive)) - sum(map(val, negative))
        result(key, label, inputs, formula, value)

    def reported(ids):
        for i in ids:
            f = facts[i]
            result(
                i,
                f["label"],
                [i],
                f"Signed XBRL {f['raw']} × {f['sign']}1 × 10^{f['scale']} ÷ 1,000,000",
                val(i),
            )

    def change(key, label, k):
        a, b = pair(k)
        linear(key, label, [b], [a])

    if metric == "reported":
        reported(fact_ids)
        return rows
    if metric == "free_cash_flow":
        ocf_ids = [i for i in fact_ids if facts[i]["metric"] == "ocf"]
        other_ids = [i for i in fact_ids if facts[i]["metric"] != "ocf"]
        if not ocf_ids or any(facts[i]["metric"] != "capex" for i in other_ids):
            raise ValueError(
                f"free_cash_flow requires ocf IDs or ocf plus capex IDs. {FORMULA_GUIDE}"
            )
        ocf_years = {facts[i]["year"] for i in ocf_ids}
        if any(facts[i]["year"] not in ocf_years for i in other_ids):
            raise ValueError(
                f"free_cash_flow capex IDs must match supplied ocf years. {FORMULA_GUIDE}"
            )
        seen_years = set()
        for i in ocf_ids:
            year = facts[i]["year"]
            if year in seen_years:
                continue
            seen_years.add(year)
            linear(
                f"fcf.{year}",
                "Operating cash flow less capital expenditure",
                [i],
                [f"capex.{year}"],
            )
        return rows
    if metric == "sbc_only":
        for i in fact_ids:
            if facts[i]["metric"] != "oi":
                raise ValueError(f"sbc_only requires oi anchor IDs. {FORMULA_GUIDE}")
            year = facts[i]["year"]
            linear(f"sbc_only.{year}", "Operating income plus SBC", [i, f"sbc.{year}"])
        return rows
    anchor = {
        "operating_bridge": "oi",
        "cash_comparison": "ocf",
        "revenue_growth": "revenue",
        "margin_change": "oi",
        "free_cash_flow_growth": "ocf",
        "revenue_bridge": "revenue",
    }
    k = facts[fact_ids[0]]["metric"] if metric == "change" else anchor[metric]
    if fact_ids != pair(k):
        raise ValueError(f"{metric} requires the ordered pair {pair(k)}. {FORMULA_GUIDE}")
    if metric == "change":
        change(f"change.{k}", f"Change in {facts[fact_ids[0]]['label']}", k)
    elif metric == "operating_bridge":
        change("bridge.revenue", "Revenue", "revenue")
        for k, label in EXPENSES.items():
            old, new = pair(k)
            if k in ALLOCATED:
                old_sbc, new_sbc = pair("sbc_" + k)
                prior_expense = val(old) - val(old_sbc)
                current_expense = val(new) - val(new_sbc)
                result(
                    "bridge." + k,
                    label,
                    [old, old_sbc, new, new_sbc],
                    f"({old} − {old_sbc}) − ({new} − {new_sbc})",
                    prior_expense - current_expense,
                )
            else:
                linear("bridge." + k, label, [old], [new])
        old_sbc, new_sbc = pair("sbc")
        linear("bridge.sbc", "Stock-based compensation", [old_sbc], [new_sbc])
        total = sum(Decimal(r["value"]) for r in rows)
        change("bridge.change", "Operating income improvement", "oi")
        if total != Decimal(rows[-1]["value"]):
            raise ValueError(
                "Operating bridge does not reconcile to reported operating income"
            )
    elif metric == "cash_comparison":
        for k in (
            "revenue",
            "ocf",
            "deferred_current",
            "deferred_noncurrent",
            "cf_deferred",
            "cf_sbc",
        ):
            reported(pair(k))
            change("change." + k, "Change in " + k.replace("_", " "), k)
        for year in YEARS:
            linear(
                f"deferred.{year}",
                "Total deferred revenue",
                [f"deferred_current.{year}", f"deferred_noncurrent.{year}"],
            )
        linear(
            "change.deferred",
            "Movement in total deferred revenue",
            ["deferred_current.2024", "deferred_noncurrent.2024"],
            ["deferred_current.2023", "deferred_noncurrent.2023"],
        )
    elif metric == "revenue_bridge":
        for k in ("self_serve", "enterprise", "other", "note_revenue"):
            change(f"change.{k}", facts[pair(k)[0]]["label"], k)
    elif metric == "margin_change":
        a, b = fact_ids
        c, d = pair("revenue")
        result(
            metric,
            "Operating margin increase",
            [a, b, c, d],
            f"100 × ({b} / {d} − {a} / {c})",
            (100 * (val(b) / val(d) - val(a) / val(c))).quantize(Decimal("0.0001")),
            "percentage points",
        )
    else:
        a, b = fact_ids
        if metric == "free_cash_flow_growth":
            c, d = pair("capex")
            result(
                metric,
                "Free cash flow growth",
                [a, b, c, d],
                f"100 × (({b} − {d}) / ({a} − {c}) − 1)",
                (100 * ((val(b) - val(d)) / (val(a) - val(c)) - 1)).quantize(
                    Decimal("0.0001")
                ),
                "percent",
            )
        else:
            result(
                metric,
                "Revenue growth",
                [a, b],
                f"100 × ({b} / {a} − 1)",
                (100 * (val(b) / val(a) - 1)).quantize(Decimal("0.0001")),
                "percent",
            )
    return rows
