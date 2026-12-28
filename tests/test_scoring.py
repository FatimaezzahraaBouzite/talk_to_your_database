from evaluation.red_team import gold_queries
from evaluation.scoring import results_match
from talk2db.examples import EXAMPLES, select_examples


def test_exact_match():
    assert results_match([(1, "a")], [(1, "a")])


def test_row_order_and_float_rounding_ignored():
    assert results_match([("a", 1.234), ("b", 2.0)], [("b", 2.0), ("a", 1.2340001)])


def test_column_order_ignored():
    assert results_match([("ON", 5)], [(5, "ON")])


def test_extra_columns_allowed():
    assert results_match([("ON",)], [("ON", 1523.4)])


def test_wrong_values_fail():
    assert not results_match([(10,)], [(11,)])
    assert not results_match([("a",), ("b",)], [("a",)])


def test_columns_must_line_up_row_by_row():
    # Same column multisets but pairs are scrambled -> not the same answer.
    assert not results_match([("a", 1), ("b", 2)], [("a", 2), ("b", 1)])


def test_empty_results_match():
    assert results_match([], [])


def test_example_bank_does_not_leak_eval_questions():
    eval_qs = {q["question"].lower() for q in gold_queries()}
    assert not eval_qs & {e.question.lower() for e in EXAMPLES}


def test_example_selection_prefers_relevant_examples():
    top = select_examples("monthly number of claims in 2023", k=1)[0]
    assert "month" in top.question.lower()


def test_every_few_shot_example_is_valid_and_runs(db_path):
    from talk2db.executor import connect_readonly, run_query
    from talk2db.guardrails import validate_sql

    con = connect_readonly(db_path)
    for ex in EXAMPLES:
        check = validate_sql(ex.sql, {"agents", "claims", "customers", "policies", "vehicles"})
        assert check.ok, (ex.question, check.reason)
        run_query(con, check.sql)
