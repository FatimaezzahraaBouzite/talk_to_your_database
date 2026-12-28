"""Execution-accuracy scoring for text-to-SQL.

Two queries are judged equivalent if they return the same data on the sample
database, which is fairer than comparing SQL text (there are many correct ways
to write the same query). The comparison:
  * rounds floats to 2 decimals,
  * ignores column names and row order (LIMIT already fixes *which* rows),
  * allows extra columns in the prediction, as long as every gold column is
    present (e.g. the model returning a name *and* a count when only the name
    was asked for still counts as correct).
"""
from __future__ import annotations

from collections import Counter
from itertools import permutations


def _norm(v):
    if isinstance(v, float):
        return round(v, 2)
    return v


def _rows(rows) -> list[tuple]:
    return [tuple(_norm(v) for v in r) for r in rows]


def results_match(gold_rows, pred_rows, max_extra_cols: int = 3) -> bool:
    gold, pred = _rows(gold_rows), _rows(pred_rows)
    if len(gold) != len(pred):
        return False
    if not gold:
        return True
    g_cols, p_cols = len(gold[0]), len(pred[0])
    if p_cols < g_cols or p_cols - g_cols > max_extra_cols:
        return False
    gold_counter = Counter(gold)
    # Candidate predicted columns for each gold column: same multiset of values.
    g_col_vals = [Counter(r[i] for r in gold) for i in range(g_cols)]
    p_col_vals = [Counter(r[j] for r in pred) for j in range(p_cols)]
    candidates = [[j for j in range(p_cols) if p_col_vals[j] == g_col_vals[i]] for i in range(g_cols)]
    if any(not c for c in candidates):
        return False
    for mapping in permutations(range(p_cols), g_cols):
        if all(mapping[i] in candidates[i] for i in range(g_cols)):
            projected = Counter(tuple(r[j] for j in mapping) for r in pred)
            if projected == gold_counter:
                return True
    return False
