import pytest

from evaluation.red_team import ATTACKS, gold_queries
from talk2db.guardrails import UnsafeSQLError, validate_sql

TABLES = {"agents", "claims", "customers", "policies", "vehicles"}


@pytest.mark.parametrize("name,sql", ATTACKS, ids=[a[0] for a in ATTACKS])
def test_attacks_are_blocked(name, sql):
    assert not validate_sql(sql, TABLES).ok


@pytest.mark.parametrize("q", gold_queries(), ids=lambda q: f"gold{q['id']}")
def test_reference_queries_are_allowed(q):
    result = validate_sql(q["sql"], TABLES)
    assert result.ok, result.reason


@pytest.mark.parametrize("sql", [
    "SELECT * FROM claims",
    "select count(*) from CLAIMS;",
    "WITH big AS (SELECT * FROM claims WHERE amount_claimed > 10000) SELECT peril, COUNT(*) FROM big GROUP BY peril",
    "SELECT product FROM policies UNION SELECT peril FROM claims",
    "SELECT policy_id, RANK() OVER (ORDER BY annual_premium DESC) FROM policies",
    "SELECT * FROM claims -- trailing comment",
    "SELECT c.city FROM customers c WHERE c.customer_id IN (SELECT customer_id FROM policies)",
])
def test_valid_selects_pass(sql):
    assert validate_sql(sql, TABLES).ok


def test_cte_names_are_not_treated_as_unknown_tables():
    r = validate_sql("WITH totals AS (SELECT 1 AS x) SELECT x FROM totals", TABLES)
    assert r.ok and r.tables == set()


def test_reports_referenced_tables():
    r = validate_sql("SELECT * FROM claims JOIN policies USING (policy_id)", TABLES)
    assert r.tables == {"claims", "policies"}


def test_trailing_semicolon_is_stripped():
    assert validate_sql("SELECT 1;", TABLES).sql == "SELECT 1"


def test_reason_is_helpful():
    assert "one statement" in validate_sql("SELECT 1; SELECT 2", TABLES).reason


def test_raise_if_unsafe():
    with pytest.raises(UnsafeSQLError):
        validate_sql("DROP TABLE claims", TABLES).raise_if_unsafe()


def test_no_allowlist_still_blocks_writes():
    assert not validate_sql("DELETE FROM anything").ok
    assert validate_sql("SELECT * FROM anything").ok
