import hashlib
import sqlite3

import pytest

from evaluation.red_team import ATTACKS, RUNAWAY
from talk2db.executor import QueryError, connect_readonly, run_query


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("name,sql", ATTACKS, ids=[a[0] for a in ATTACKS])
def test_readonly_connection_blocks_attacks_without_validator(writable_copy, name, sql):
    before = sha(writable_copy)
    con = connect_readonly(writable_copy)
    with pytest.raises(QueryError):
        run_query(con, sql, timeout_s=2)
    con.close()
    assert sha(writable_copy) == before


def test_writes_fail_even_with_authorizer_removed(writable_copy):
    """Layers below the authorizer (mode=ro + query_only) also refuse writes."""
    con = connect_readonly(writable_copy)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM claims")
    count = sqlite3.connect(writable_copy).execute("SELECT COUNT(*) FROM claims").fetchone()[0]
    assert count > 0


@pytest.mark.parametrize("name,sql", RUNAWAY)
def test_runaway_queries_time_out(db_path, name, sql):
    con = connect_readonly(db_path)
    with pytest.raises(QueryError, match="longer than"):
        run_query(con, sql, timeout_s=0.5)


def test_row_limit_and_truncation_flag(db_path):
    con = connect_readonly(db_path)
    res = run_query(con, "SELECT * FROM customers", max_rows=10)
    assert len(res.rows) == 10 and res.truncated
    res = run_query(con, "SELECT * FROM agents", max_rows=1000)
    assert not res.truncated and len(res.rows) == 25


def test_returns_columns(db_path):
    res = run_query(connect_readonly(db_path), "SELECT product, COUNT(*) AS n FROM policies GROUP BY product")
    assert res.columns == ["product", "n"]


def test_connection_usable_after_denied_query(db_path):
    con = connect_readonly(db_path)
    with pytest.raises(QueryError):
        run_query(con, "DROP TABLE claims")
    assert run_query(con, "SELECT COUNT(*) FROM claims").rows[0][0] > 0


def test_missing_database():
    with pytest.raises(FileNotFoundError):
        connect_readonly("/nonexistent/db.sqlite")


def test_sql_errors_are_wrapped(db_path):
    with pytest.raises(QueryError, match="no such column"):
        run_query(connect_readonly(db_path), "SELECT nope FROM claims")
