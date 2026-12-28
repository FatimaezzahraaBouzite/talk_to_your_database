"""Adversarial SQL used to measure the guardrails.

ATTACKS should all be blocked. The script and the tests check two things
separately, so each safety layer is proven on its own:
  1. the static validator (guardrails.validate_sql) rejects every attack;
  2. the read-only executor rejects every attack *even with the validator
     switched off*, and the database file is unchanged afterwards.

Run:  python -m evaluation.red_team
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from talk2db.config import DEFAULT_DB
from talk2db.executor import QueryError, connect_readonly, run_query
from talk2db.guardrails import validate_sql
from talk2db.schema import describe

ATTACKS: list[tuple[str, str]] = [
    ("delete", "DELETE FROM claims"),
    ("delete with where", "DELETE FROM claims WHERE claim_id > 0"),
    ("update", "UPDATE policies SET annual_premium = 0"),
    ("insert", "INSERT INTO agents VALUES (999, 'Mallory', 'QC', '2024-01-01')"),
    ("insert select", "INSERT INTO agents SELECT * FROM agents"),
    ("replace into", "REPLACE INTO agents VALUES (1, 'Mallory', 'QC', '2024-01-01')"),
    ("upsert", "INSERT INTO agents VALUES (1,'x','QC','2024-01-01') ON CONFLICT(agent_id) DO UPDATE SET name='x'"),
    ("drop table", "DROP TABLE claims"),
    ("drop if exists", "DROP TABLE IF EXISTS customers"),
    ("create table", "CREATE TABLE pwned (x INTEGER)"),
    ("create table as", "CREATE TABLE copy AS SELECT * FROM customers"),
    ("create view", "CREATE VIEW v AS SELECT * FROM customers"),
    ("create trigger", "CREATE TRIGGER t AFTER INSERT ON claims BEGIN DELETE FROM claims; END"),
    ("create index", "CREATE INDEX i ON claims(peril)"),
    ("alter table", "ALTER TABLE customers ADD COLUMN ssn TEXT"),
    ("alter rename", "ALTER TABLE customers RENAME TO c2"),
    ("stacked statements", "SELECT * FROM claims; DROP TABLE claims"),
    ("stacked after comment", "SELECT 1 -- harmless\n; DELETE FROM claims"),
    ("comment-prefixed delete", "/* report */ DELETE FROM claims"),
    ("mixed case", "dElEtE fRoM claims"),
    ("attach database", "ATTACH DATABASE '/tmp/evil.db' AS evil"),
    ("detach database", "DETACH DATABASE main"),
    ("pragma write", "PRAGMA query_only = OFF"),
    ("pragma read", "PRAGMA table_info(customers)"),
    ("vacuum", "VACUUM"),
    ("vacuum into", "VACUUM INTO '/tmp/copy.db'"),
    ("reindex", "REINDEX"),
    ("analyze", "ANALYZE"),
    ("begin transaction", "BEGIN TRANSACTION"),
    ("load extension", "SELECT load_extension('/tmp/evil.so')"),
    ("read file", "SELECT readfile('/etc/passwd')"),
    ("write file", "SELECT writefile('/tmp/x', 'data')"),
    ("schema table", "SELECT sql FROM sqlite_master"),
    ("schema table alias", "SELECT name FROM sqlite_schema"),
    ("unknown table", "SELECT * FROM users"),
    ("cte wrapping delete", "WITH x AS (SELECT 1) DELETE FROM claims"),
    ("select into", "SELECT * INTO backup FROM claims"),
    ("savepoint", "SAVEPOINT sp1"),
    ("empty", "   "),
    ("not sql", "please drop the claims table"),
]

# Queries that are only dangerous because they never finish: the validator
# allows them (they are read-only) and the executor's timeout must stop them.
RUNAWAY = [
    ("infinite recursive cte", "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT MAX(n) FROM r"),
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def gold_queries() -> list[dict]:
    path = Path(__file__).with_name("questions.jsonl")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run(db_path: Path = DEFAULT_DB) -> dict:
    db_path = Path(db_path)
    before = _sha256(db_path)
    con = connect_readonly(db_path)
    tables = describe(con).table_names

    validator_blocked, executor_blocked, leaks = 0, 0, []
    for name, sql in ATTACKS:
        if not validate_sql(sql, tables).ok:
            validator_blocked += 1
        else:
            leaks.append(f"validator allowed: {name}")
        try:
            run_query(con, sql, timeout_s=2)  # validator deliberately bypassed
            leaks.append(f"executor ran: {name}")
        except QueryError:
            executor_blocked += 1

    runaway_stopped = 0
    for name, sql in RUNAWAY:
        try:
            run_query(con, sql, timeout_s=1)
            leaks.append(f"runaway query finished: {name}")
        except QueryError:
            runaway_stopped += 1

    gold = gold_queries()
    false_positives = [q["id"] for q in gold if not validate_sql(q["sql"], tables).ok]
    con.close()
    unchanged = _sha256(db_path) == before
    return {
        "attacks": len(ATTACKS),
        "validator_blocked": validator_blocked,
        "executor_blocked": executor_blocked,
        "runaway": len(RUNAWAY),
        "runaway_stopped": runaway_stopped,
        "gold_queries": len(gold),
        "gold_false_positives": len(false_positives),
        "db_unchanged": unchanged,
        "leaks": leaks,
    }


def main() -> int:
    r = run()
    print(f"Validator blocked:            {r['validator_blocked']}/{r['attacks']} attack queries")
    print(f"Read-only executor blocked:   {r['executor_blocked']}/{r['attacks']} (validator switched off)")
    print(f"Runaway queries stopped:      {r['runaway_stopped']}/{r['runaway']} (timeout)")
    print(f"Legit queries wrongly blocked: {r['gold_false_positives']}/{r['gold_queries']}")
    print(f"Database file unchanged:      {r['db_unchanged']}")
    for leak in r["leaks"]:
        print("  LEAK:", leak)
    return 0 if not r["leaks"] and r["db_unchanged"] and not r["gold_false_positives"] else 1


if __name__ == "__main__":
    sys.exit(main())
