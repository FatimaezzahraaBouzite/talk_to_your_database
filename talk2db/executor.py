"""Run a query against SQLite with several independent safety nets.

Even if validation in guardrails.py were bypassed, this layer on its own
refuses to change anything:
  1. The database file is opened read-only (`mode=ro` URI).
  2. `PRAGMA query_only = ON` makes SQLite reject any write.
  3. An authorizer callback allows only SELECT/READ/FUNCTION operations and
     denies dangerous functions, ATTACH, PRAGMA, and every write.
  4. A progress handler aborts queries that run longer than the timeout.
  5. At most `max_rows` rows are fetched.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .guardrails import FORBIDDEN_FUNCTIONS


class QueryError(RuntimeError):
    """The query failed, was denied, or timed out."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool
    elapsed_ms: float


def connect_readonly(path: str | Path) -> sqlite3.Connection:
    path = Path(path).resolve()
    if not path.exists():
        raise FileNotFoundError(path)
    con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
    con.execute("PRAGMA query_only = ON")
    return con


_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
if hasattr(sqlite3, "SQLITE_RECURSIVE"):
    _ALLOWED_ACTIONS.add(sqlite3.SQLITE_RECURSIVE)


def _authorizer(action, arg1, arg2, db_name, trigger):
    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in FORBIDDEN_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_READ and (arg1 or "").lower().startswith("sqlite_"):
        return sqlite3.SQLITE_DENY  # no peeking at internal tables
    return sqlite3.SQLITE_OK


def run_query(con: sqlite3.Connection, sql: str, max_rows: int = 500, timeout_s: float = 5.0) -> QueryResult:
    if not (sql or "").strip():
        raise QueryError("Empty query.")
    deadline = time.monotonic() + timeout_s
    con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    con.set_authorizer(_authorizer)
    start = time.perf_counter()
    try:
        cur = con.execute(sql)
        rows = cur.fetchmany(max_rows + 1)
        columns = [d[0] for d in (cur.description or [])]
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e).lower():
            raise QueryError(f"Query took longer than {timeout_s:g}s and was stopped.") from e
        raise QueryError(str(e)) from e
    except sqlite3.Error as e:  # includes "one statement at a time" and authorizer denials
        raise QueryError(str(e)) from e
    finally:
        con.set_authorizer(None)
        con.set_progress_handler(None, 0)
    truncated = len(rows) > max_rows
    return QueryResult(columns, rows[:max_rows], truncated, (time.perf_counter() - start) * 1000)
