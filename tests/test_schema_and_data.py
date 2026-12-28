import sqlite3

from talk2db.sample_data import build
from talk2db.schema import describe


def test_schema_lists_all_tables(db_path):
    schema = describe(db_path)
    assert schema.table_names == {"agents", "claims", "customers", "policies", "vehicles"}


def test_schema_prompt_has_values_ranges_and_joins(db_path):
    text = describe(db_path).to_prompt()
    assert "claims.status values: 'closed', 'denied', 'open'" in text
    assert "claims.claim_date range: " in text
    assert "join: claims.policy_id = policies.policy_id" in text
    assert "sample rows" in text
    assert "sqlite_" not in text


def test_sample_data_is_deterministic(tmp_path):
    a, b = build(tmp_path / "a.db"), build(tmp_path / "b.db")
    assert a.read_bytes() == b.read_bytes()


def test_sample_data_is_consistent(db_path):
    con = sqlite3.connect(db_path)
    orphans = con.execute("SELECT COUNT(*) FROM claims WHERE policy_id NOT IN (SELECT policy_id FROM policies)").fetchone()[0]
    assert orphans == 0
    bad_paid = con.execute("SELECT COUNT(*) FROM claims WHERE status != 'closed' AND amount_paid != 0").fetchone()[0]
    assert bad_paid == 0
