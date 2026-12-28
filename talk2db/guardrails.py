"""Static validation of LLM-generated SQL before it ever touches the database.

This is the first of two safety layers (the second is the read-only connection
in executor.py). The rule is simple: only a single, read-only query over known
tables is allowed. The SQL is parsed into a syntax tree with sqlglot instead of
being checked with regexes, so tricks like comments, odd casing, or a second
statement hidden after a semicolon don't get through.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

# sqlglot warns when it falls back to a generic Command node; those are rejected anyway.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

# Statement types that write, change schema, or touch the connection/session.
_FORBIDDEN_NAMES = [
    "Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter", "TruncateTable",
    "Command", "Pragma", "Attach", "Detach", "Transaction", "Commit", "Rollback",
    "Set", "Use", "Analyze", "Copy", "LoadData", "Grant", "Revoke", "Into",
]
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, n) for n in _FORBIDDEN_NAMES if hasattr(exp, n)
)

# SQLite functions that can read/write files or load native code.
FORBIDDEN_FUNCTIONS = {
    "load_extension", "readfile", "writefile", "edit", "fts3_tokenizer",
    "zipfile", "sqlar_compress", "sqlar_uncompress", "randomblob",
}


class UnsafeSQLError(ValueError):
    """Raised when generated SQL fails validation."""


@dataclass
class ValidationResult:
    ok: bool
    sql: str
    reason: str = ""
    tables: set[str] = field(default_factory=set)

    def raise_if_unsafe(self) -> None:
        if not self.ok:
            raise UnsafeSQLError(self.reason)


def _function_name(node: exp.Expression) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    return (node.sql_name() or "").lower()


def validate_sql(sql: str, allowed_tables: set[str] | None = None, dialect: str = "sqlite") -> ValidationResult:
    """Check that `sql` is a single read-only SELECT over allowed tables.

    Returns a ValidationResult; never raises on bad input.
    """
    cleaned = (sql or "").strip().rstrip(";").strip()
    if not cleaned:
        return ValidationResult(False, sql, "Empty query.")

    try:
        statements = [s for s in sqlglot.parse(cleaned, read=dialect) if s is not None]
    except ParseError as e:
        return ValidationResult(False, cleaned, f"Could not parse SQL: {str(e).splitlines()[0]}")

    if len(statements) != 1:
        return ValidationResult(False, cleaned, f"Exactly one statement is allowed (found {len(statements)}).")
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        return ValidationResult(False, cleaned, f"Only SELECT queries are allowed (got {tree.key.upper()}).")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return ValidationResult(False, cleaned, f"Forbidden operation: {node.key.upper()}.")
        if isinstance(node, exp.Func) and _function_name(node) in FORBIDDEN_FUNCTIONS:
            return ValidationResult(False, cleaned, f"Forbidden function: {_function_name(node)}().")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    tables = {t.name.lower() for t in tree.find_all(exp.Table) if t.name}
    real_tables = tables - cte_names
    if allowed_tables is not None:
        allowed = {t.lower() for t in allowed_tables}
        unknown = sorted(real_tables - allowed)
        if unknown:
            return ValidationResult(False, cleaned, f"Unknown or disallowed table(s): {', '.join(unknown)}.")

    return ValidationResult(True, cleaned, tables=real_tables)
