"""Bundle the same verified React brief for an interviewer who only has a browser."""

import base64
import html
import json
import re

from .example import QUESTION, saved_report
from .source import FILING, FILING_INFO, ROOT, parse_filing


def export():
    dist = ROOT / "frontend/dist"
    template = (dist / "index.html").read_text()
    report = saved_report(parse_filing(FILING.read_bytes()))
    data = {
        "/example": report,
        "/filings": {
            "filings": [FILING_INFO],
            "live": False,
            "example_question": QUESTION,
        },
    }
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    script = next((dist / "assets").glob("index-*.js")).read_text()
    css = next((dist / "assets").glob("index-*.css")).read_text()

    def embed_font(match):
        font = dist / match.group(1)
        b64 = base64.b64encode(font.read_bytes()).decode()
        return f"url(data:font/{font.suffix[1:]};base64,{b64})"

    css = re.sub(r"url\(/(assets/[^)]+)\)", embed_font, css)
    template = re.sub(
        r'<link rel="stylesheet"[^>]+>', lambda _: f"<style>{css}</style>", template
    )
    template = re.sub(r'<script type="module"[^>]+></script>', "", template)
    licenses = []
    for package in (
        "react",
        "react-dom",
        "scheduler",
        "@fontsource/instrument-serif",
        "@fontsource/dm-sans",
    ):
        licenses.append(
            package
            + "\n"
            + (ROOT / "frontend/node_modules" / package / "LICENSE").read_text()
        )
    notices = (
        '<template id="third-party-notices">'
        + html.escape("\n".join(licenses))
        + "</template>"
    )
    safe_script = script.replace("</script", r"<\/script")
    body = f"{notices}<script>window.savedFiling={payload}</script><script type='module'>{safe_script}</script>"
    output = ROOT / "Vimeo-finance-brief.html"
    output.write_text(template.replace("</body>", body + "</body>"))
    print(output)


if __name__ == "__main__":
    export()
