import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from diligence import db
from diligence.source import FILING, parse_filing


@pytest.fixture
def database(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run real PostgreSQL integration tests")
    namespace = "fdd_test_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(namespace)))
        try:
            monkeypatch.setenv(
                "DATABASE_URL",
                make_conninfo(url, options=f"-c search_path={namespace}"),
            )
            snapshot = parse_filing(FILING.read_bytes())
            with db.connect() as app_conn:
                db.schema(app_conn)
                db.publish(app_conn, snapshot)
            yield snapshot
        finally:
            conn.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(namespace))
            )
