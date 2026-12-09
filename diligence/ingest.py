"""python -m diligence.ingest [--fetch] [--check-only]"""

import argparse
import logging
import os
import re
import time
import urllib.request
from tempfile import NamedTemporaryFile

from . import db
from .finance import tie_out
from .source import FILING, URL, parse_filing

log = logging.getLogger(__name__)


def fetch():
    agent = os.environ.get("SEC_USER_AGENT", "")
    if not re.search(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", agent):
        raise SystemExit(
            "Set SEC_USER_AGENT to a project identifier and your genuine contact email."
        )
    time.sleep(1)  # One pinned request, no parallel downloads or automatic retries.
    with urllib.request.urlopen(
        urllib.request.Request(URL, headers={"User-Agent": agent}), timeout=30
    ) as r:
        raw = r.read(8_000_001)
    parse_filing(raw)  # Validate before replacing the local immutable input.
    with NamedTemporaryFile(dir=FILING.parent, delete=False) as tmp:
        tmp.write(raw)
    os.replace(tmp.name, FILING)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--non-fatal", action="store_true")
    args = parser.parse_args()
    if args.fetch:
        fetch()
    snapshot = parse_filing(FILING.read_bytes())
    print(snapshot.hash, tie_out(snapshot.facts))
    if not args.check_only:
        try:
            with db.connect() as conn:
                db.schema(conn)
                db.publish(conn, snapshot)
            print(
                f"Published {len(snapshot.facts)} observations and {len(snapshot.excerpts)} excerpts."
            )
        except Exception as err:
            if not args.non_fatal:
                raise
            log.warning(
                "Database ingest failed (%s); continuing without database.",
                type(err).__name__,
            )


if __name__ == "__main__":
    main()
