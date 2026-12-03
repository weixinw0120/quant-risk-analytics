"""Security master and ticker history against a real PostgreSQL.

Skipped unless QRA_DB_TESTS=1. Connection settings come from the usual PG*
variables (see qra.db.connect). Every test runs inside one transaction that is
rolled back afterwards, so the database is left unchanged.
"""

import os
from datetime import date

import psycopg
import pytest

from qra import db

META = "SEC0001"  # internal id for Meta Platforms; never changes


@pytest.fixture
def conn():
    if os.getenv("QRA_DB_TESTS") != "1":
        pytest.skip("set QRA_DB_TESTS=1 to run database tests")
    c = db.connect()
    db.init_schema(c)  # DDL is transactional in PostgreSQL, so this is rolled back too
    yield c
    c.rollback()
    c.close()


@pytest.fixture
def meta(conn):
    """Meta traded as FB from its IPO until 2022-06-08, and as META from 2022-06-09."""
    db.upsert_security(conn, META, "Meta Platforms")
    # [valid_from, valid_to): FB's last day is 06-08, so its valid_to is 06-09
    db.add_ticker(conn, META, "FB", date(2012, 5, 18), date(2022, 6, 9))
    db.add_ticker(conn, META, "META", date(2022, 6, 9))  # valid_to=None: still in use
    return conn


@pytest.mark.parametrize(
    ("on", "expected"),
    [
        (date(2021, 6, 30), "FB"),
        (date(2022, 6, 8), "FB"),     # last day as FB
        (date(2022, 6, 9), "META"),   # first day as META: start date is included
        (date(2012, 5, 17), None),    # day before the IPO
    ],
    ids=["mid_fb", "last_fb_day", "first_meta_day", "before_ipo"],
)
def test_ticker_on(meta, on, expected):
    assert db.ticker_on(meta, META, on) == expected


@pytest.mark.parametrize(
    ("ticker", "on", "expected"),
    [
        ("FB", date(2021, 6, 30), META),
        ("FB", date(2023, 1, 1), None),     # FB retired; nobody uses it now
        ("META", date(2023, 1, 1), META),
        ("META", date(2022, 6, 8), None),   # day before META started
        ("META", date(2022, 6, 9), META),   # first day as META: start date is included
    ],
    ids=["fb_in_use", "fb_retired", "meta_in_use", "meta_before_start", "meta_first_day"],
)
def test_security_id_for(meta, ticker, on, expected):
    assert db.security_id_for(meta, ticker, on) == expected


def test_add_ticker_unknown_security_raises(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        db.add_ticker(conn, "NO_SUCH_ID", "XXX", date(2022, 6, 8))


def test_add_ticker_empty_interval_raises(conn):
    db.upsert_security(conn, "SEC_TEST", "Test Co")
    with pytest.raises(psycopg.errors.CheckViolation):
        db.add_ticker(conn, "SEC_TEST", "TST", date(2022, 6, 8), date(2022, 6, 8))
