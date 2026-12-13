from decimal import Decimal as D

import pytest

from diligence import db
from diligence.finance import tie_out
from diligence.source import FILING, parse_filing


@pytest.fixture
def snapshot():
    return parse_filing(FILING.read_bytes())


def test_independent_statement_observations(snapshot):
    facts = snapshot.facts
    for year, earnings, cash, restricted, total in [
        (2023, "22.032", "301.372", "0.064", "301.436"),
        (2024, "27.012", "325.276", "0.217", "325.493"),
    ]:
        assert [
            facts[f"{k}.{year}"]["value"]
            for k in (
                "net_income",
                "cf_net_income",
                "cash",
                "restricted_cash",
                "ending_cash",
            )
        ] == [earnings, earnings, cash, restricted, total]
        assert (
            facts[f"net_income.{year}"]["anchor"]
            != facts[f"cf_net_income.{year}"]["anchor"]
        )
        assert tie_out(facts)[year] == {"cash": 0, "earnings": 0}


@pytest.mark.parametrize("fid", ["cf_net_income.2023", "ending_cash.2024"])
def test_failed_tie_out_prevents_publication(snapshot, fid):
    snapshot.facts[fid]["value"] = "0"
    with pytest.raises(ValueError, match="tie-out failed"):
        db.publish(
            None, snapshot
        )  # Failure must precede even opening a DB transaction.


def test_hash_gate():
    with pytest.raises(ValueError, match="Unreviewed"):
        parse_filing(FILING.read_bytes() + b" ")


def test_bridge_and_signed_sbc(snapshot):
    from diligence.finance import calculate, pair

    facts = snapshot.facts
    rows = calculate(facts, "operating_bridge", pair("oi"))
    amounts = {r["key"]: D(r["value"]) for r in rows}
    assert amounts == {
        "bridge.revenue": D("-.208"),
        "bridge.cost": D(".606"),
        "bridge.rd": D("-4.352"),
        "bridge.marketing": D("27.941"),
        "bridge.ga": D("-.778"),
        "bridge.depreciation": D("1.641"),
        "bridge.amortization": D("1.449"),
        "bridge.sbc": D("-20.663"),
        "bridge.change": D("5.636"),
    }
    assert sum(D(r["value"]) for r in rows[:-1]) == D(rows[-1]["value"])
    assert D(facts["sbc_ga.2023"]["value"]) == D("-14.368")
    assert [r["value"] for r in calculate(facts, "sbc_only", pair("oi"))] == [
        "25.089",
        "51.388",
    ]
    facts["sbc_ga.2023"]["value"] = "14.368"
    with pytest.raises(ValueError, match="SBC allocations"):
        tie_out(facts)


def test_deferred_and_cash_flow(snapshot):
    from diligence.finance import calculate, pair

    rows = calculate(snapshot.facts, "cash_comparison", pair("ocf"))
    v = {r["key"]: r["value"] for r in rows}
    assert [v[k] for k in ("ocf.2023", "ocf.2024", "change.ocf")] == [
        "37.785",
        "56.861",
        "19.076",
    ]
    assert [
        v[k]
        for k in (
            "deferred.2023",
            "deferred.2024",
            "change.deferred",
            "cf_deferred.2023",
            "cf_deferred.2024",
        )
    ] == ["169.826", "162.435", "-7.391", "4.128", "-5.338"]


def test_free_cash_flow_accepts_ocf_or_ocf_plus_capex(snapshot):
    from diligence.finance import calculate

    ocf_only = calculate(snapshot.facts, "free_cash_flow", ["ocf.2024"])
    ocf_plus_capex = calculate(
        snapshot.facts, "free_cash_flow", ["ocf.2024", "capex.2024"]
    )
    assert ocf_only == ocf_plus_capex
    assert len(ocf_only) == 1
    assert ocf_only[0]["value"] == "56.639"
    assert ocf_only[0]["inputs"] == ["ocf.2024", "capex.2024"]

    with pytest.raises(ValueError, match="Valid formulas:"):
        calculate(snapshot.facts, "free_cash_flow", ["capex.2024"])


def test_percentage_calculations_are_rounded_not_27_digits(snapshot):
    from diligence.finance import calculate, pair

    margin = calculate(snapshot.facts, "margin_change", pair("oi"))[0]
    rev_g = calculate(snapshot.facts, "revenue_growth", pair("revenue"))[0]
    fcf_g = calculate(snapshot.facts, "free_cash_flow_growth", pair("ocf"))[0]
    assert margin["value"] == "1.3531"
    assert rev_g["value"] == "-0.0499"
    assert fcf_g["value"] == "50.3278"
