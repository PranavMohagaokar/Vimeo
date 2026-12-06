"""Reviewed observation map for one immutable inline-XBRL filing."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
FILING = ROOT / "data/vmeo-20241231.htm"
ACCESSION = "0001837686-25-000024"
URL = "https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm"
HASH = "d579459fd7893349c345d3f79eba92af752b61b100b52087c5844d123ce87c82"
NS = {"h": "http://www.w3.org/1999/xhtml", "x": "http://www.xbrl.org/2003/instance"}
YEARS = (2023, 2024)

# Each pair of adjacent filing IDs is the FY24 and FY23 observation on ONE row.
ROWS = {
    "Balance sheet": {"cash": 54},
    "Statement of operations": {
        "revenue": 128,
        "cost": 131,
        "rd": 137,
        "marketing": 140,
        "ga": 143,
        "depreciation": 146,
        "amortization": 149,
        "oi": 155,
        "net_income": 170,
        "sbc_cost": 179,
        "sbc_rd": 182,
        "sbc_marketing": 185,
        "sbc_ga": 188,
        "sbc": 191,
    },
    "Statement of cash flows": {
        "cf_net_income": 285,
        "cf_sbc": 288,
        "cf_deferred": 318,
        "ocf": 321,
        "capex": 327,
        "ending_cash": 366,
    },
    "Note 3 · Revenue": {
        "self_serve": 439,
        "enterprise": 442,
        "other": 445,
        "note_revenue": 448,
        "deferred_current": 464,
        "deferred_noncurrent": 466,
    },
    "Note 16 · Cash reconciliation": {"restricted_cash": 980},
}
FILING_INFO = {
    "hash": HASH,
    "accession": ACCESSION,
    "label": "Vimeo · FY2024 Form 10-K",
    "url": URL,
    "period_end": "2024-12-31",
}
PARAGRAPHS = {
    "ad_spend": ("MD&A", "Sales and marketing expense decreased $31.6"),
    "ga_turnover": ("MD&A", "General and administrative expense increased $27.4"),
    "oi_drivers": ("MD&A", "Operating income increased $5.6"),
    "dilution": (
        "MD&A",
        "Stock-based compensation expense consists of expense associated",
    ),
    "cash_drivers": (
        "MD&A",
        "Net cash provided by operating activities included net earnings of $27.0",
    ),
    "deferred_policy": (
        "Note 2 · Accounting policies",
        "Deferred revenue consists of payments",
    ),
    "recognition": (
        "Note 3 · Revenue",
        "During the year ended December 31, 2024, Vimeo recognized $165.8",
    ),
}


@dataclass
class Snapshot:
    hash: str
    facts: dict
    excerpts: dict


def normalized(element):
    return " ".join("".join(element.itertext()).split())


def parse_filing(raw: bytes) -> Snapshot:
    digest = sha256(raw).hexdigest()
    if digest != HASH:
        raise ValueError(f"Unreviewed filing SHA-256 {digest}")
    root = etree.fromstring(
        raw, etree.XMLParser(resolve_entities=False, no_network=True)
    )
    ids = {e.get("id"): e for e in root.iter() if e.get("id")}
    facts, excerpts = {}, {}

    def add_excerpt(key, section, anchor, text, location):
        excerpts[key] = {
            "id": key,
            "section": section,
            "location": location,
            "text": text,
            "url": f"{URL}#{anchor}",
            "accession": ACCESSION,
            "snapshot": digest,
        }

    for section, rows in ROWS.items():
        for key, first in rows.items():
            row = ids[f"f-{first}"].xpath("ancestor::h:tr[1]", namespaces=NS)[0]
            cells = [normalized(td) for td in row]
            label = cells[0]
            add_excerpt(
                key, section, f"f-{first}", " ".join(filter(None, cells)), label
            )
            for year in YEARS:
                anchor = f"f-{first + 2024 - year}"
                tag = ids[anchor]
                ctx = ids[tag.get("contextRef")]
                start = ctx.findtext(".//x:startDate", namespaces=NS)
                end = ctx.findtext(".//x:endDate", namespaces=NS) or ctx.findtext(
                    ".//x:instant", namespaces=NS
                )
                unit = ids[tag.get("unitRef")].findtext("x:measure", namespaces=NS)
                if (
                    end != f"{year}-12-31"
                    or start not in (None, f"{year}-01-01")
                    or unit != "iso4217:USD"
                    or tag.get("scale") != "3"
                    or ctx.findtext(".//x:identifier", namespaces=NS) != "0001837686"
                ):
                    raise ValueError(f"Unexpected period, issuer or unit at {anchor}")
                raw_value = normalized(tag)
                sign = tag.get("sign", "+")
                usd = Decimal(sign + raw_value.replace(",", "")) * 10 ** int(
                    tag.get("scale")
                )
                fid = f"{key}.{year}"
                facts[fid] = {
                    "id": fid,
                    "metric": key,
                    "year": year,
                    "value": str((usd / 1_000_000).quantize(Decimal(".001"))),
                    "unit": "USD millions",
                    "currency": "USD",
                    "scale": int(tag.get("scale")),
                    "decimals": tag.get("decimals"),
                    "raw": raw_value,
                    "sign": sign,
                    "displayed": normalized(
                        tag.xpath("ancestor::h:td[1]", namespaces=NS)[0]
                    ),
                    "label": label,
                    "section": section,
                    "source": key,
                    "anchor": anchor,
                    "url": f"{URL}#{anchor}",
                    "concept": tag.get("name"),
                    "context": ctx.get("id"),
                    "start": start,
                    "end": end,
                    "dimensions": ctx.xpath(
                        ".//*[local-name()='explicitMember']/text()"
                    ),
                }
    paragraphs = root.xpath("//h:div[h:span]", namespaces=NS)
    for key, (section, prefix) in PARAGRAPHS.items():
        matches = [p for p in paragraphs if normalized(p).startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f"Expected one filing paragraph for {key}")
        p = matches[0]
        anchor = p.xpath("preceding::h:div[@id][1]/@id", namespaces=NS)[0]
        add_excerpt(key, section, anchor, normalized(p), prefix.split("$")[0].strip())
    return Snapshot(digest, facts, excerpts)
