import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .finance import tie_out
from .source import Snapshot


def connect():
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=5
    )


def schema(conn):
    conn.execute(Path(__file__).with_name("schema.sql").read_text())


def publish(conn, snapshot):
    tie_out(snapshot.facts)
    # Both tables become visible in the same commit, only after all checks.
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO excerpts VALUES (%(snapshot)s,%(id)s,%(accession)s,%(section)s,
            %(location)s,%(text)s,%(url)s) ON CONFLICT DO NOTHING""",
            snapshot.excerpts.values(),
        )
        cur.executemany(
            """INSERT INTO facts VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            [
                (
                    snapshot.hash,
                    f["id"],
                    f["source"],
                    f["value"],
                    f["unit"],
                    f["section"],
                    f["start"],
                    f["end"],
                    Jsonb(f),
                )
                for f in snapshot.facts.values()
            ],
        )


def load(conn, digest):
    rows = conn.execute(
        "SELECT id,value,provenance FROM facts WHERE snapshot=%s", (digest,)
    ).fetchall()
    if not rows:
        raise ValueError("Unpublished snapshot")
    facts = {r["id"]: dict(r["provenance"], value=str(r["value"])) for r in rows}
    excerpts = conn.execute(
        """SELECT id,snapshot,accession,section,location,body AS text,url
                              FROM excerpts WHERE snapshot=%s""",
        (digest,),
    ).fetchall()
    return Snapshot(digest, facts, {r["id"]: r for r in excerpts})
