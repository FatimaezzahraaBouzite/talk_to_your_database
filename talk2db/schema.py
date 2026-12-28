"""Turn a SQLite database into a compact, LLM-friendly schema description.

Good schema prompting is most of the battle in text-to-SQL. Besides table and
column names, the description includes:
  * the original CREATE statements (with their inline comments),
  * the allowed values of low-cardinality text columns (e.g. status codes),
  * the date range of date columns,
  * a couple of sample rows per table.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .executor import connect_readonly

LOW_CARDINALITY = 12   # list distinct values if a text column has at most this many
SAMPLE_ROWS = 2


@dataclass
class Column:
    name: str
    type: str
    distinct_values: list[str] | None = None
    min_value: str | None = None
    max_value: str | None = None


@dataclass
class Table:
    name: str
    create_sql: str
    row_count: int
    columns: list[Column] = field(default_factory=list)
    foreign_keys: list[tuple[str, str, str]] = field(default_factory=list)  # (col, ref_table, ref_col)
    sample_rows: list[tuple] = field(default_factory=list)


@dataclass
class Schema:
    tables: list[Table]

    @property
    def table_names(self) -> set[str]:
        return {t.name.lower() for t in self.tables}

    def to_prompt(self) -> str:
        parts: list[str] = []
        for t in self.tables:
            parts.append(t.create_sql.strip() + ";")
            notes = [f"-- {t.name}: {t.row_count:,} rows"]
            for c in t.columns:
                if c.distinct_values is not None:
                    vals = ", ".join(repr(v) for v in c.distinct_values)
                    notes.append(f"-- {t.name}.{c.name} values: {vals}")
                elif c.min_value is not None:
                    notes.append(f"-- {t.name}.{c.name} range: {c.min_value} to {c.max_value}")
            for fk_col, ref_t, ref_c in t.foreign_keys:
                notes.append(f"-- join: {t.name}.{fk_col} = {ref_t}.{ref_c}")
            if t.sample_rows:
                cols = ", ".join(c.name for c in t.columns)
                notes.append(f"-- sample rows ({cols}):")
                notes.extend(f"--   {row}" for row in t.sample_rows)
            parts.append("\n".join(notes))
        return "\n\n".join(parts)


def _looks_like_date(values: list) -> bool:
    return bool(values) and all(isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-" for v in values)


def describe(con_or_path: sqlite3.Connection | str | Path) -> Schema:
    con = connect_readonly(con_or_path) if not isinstance(con_or_path, sqlite3.Connection) else con_or_path
    tables: list[Table] = []
    rows = con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    for name, create_sql in rows:
        q = f'"{name}"'
        table = Table(name=name, create_sql=create_sql, row_count=con.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0])
        for _cid, cname, ctype, *_ in con.execute(f"PRAGMA table_info({q})"):
            col = Column(cname, ctype)
            cq = f'"{cname}"'
            if ctype.upper() == "TEXT":
                n_distinct = con.execute(f"SELECT COUNT(DISTINCT {cq}) FROM {q}").fetchone()[0]
                sample = [r[0] for r in con.execute(f"SELECT {cq} FROM {q} WHERE {cq} IS NOT NULL LIMIT 20")]
                if _looks_like_date(sample):
                    col.min_value, col.max_value = con.execute(f"SELECT MIN({cq}), MAX({cq}) FROM {q}").fetchone()
                elif n_distinct <= LOW_CARDINALITY:
                    col.distinct_values = [r[0] for r in con.execute(f"SELECT DISTINCT {cq} FROM {q} ORDER BY 1")]
            table.columns.append(col)
        for fk in con.execute(f"PRAGMA foreign_key_list({q})"):
            table.foreign_keys.append((fk[3], fk[2], fk[4]))
        table.sample_rows = con.execute(f"SELECT * FROM {q} LIMIT {SAMPLE_ROWS}").fetchall()
        tables.append(table)
    return Schema(tables)
