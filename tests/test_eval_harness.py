from evaluation.red_team import gold_queries, run as run_red_team
from evaluation.run_eval import OracleLLM, evaluate, results_markdown, summarize
from talk2db.pipeline import TalkToDB


def test_oracle_scores_100_percent(db_path):
    qs = gold_queries()
    records = evaluate(TalkToDB(db_path, OracleLLM(qs)), qs)
    summary = summarize(records, "oracle", (0, 0))
    assert summary["correct"] == summary["questions"] == len(qs)
    assert summary["valid_sql_first_try"] == len(qs)


def test_red_team_report_has_no_leaks(db_path):
    report = run_red_team(db_path)
    assert report["leaks"] == []
    assert report["validator_blocked"] == report["executor_blocked"] == report["attacks"]
    assert report["db_unchanged"] and report["gold_false_positives"] == 0


def test_results_markdown_mentions_accuracy(db_path):
    qs = gold_queries()[:3]
    records = evaluate(TalkToDB(db_path, OracleLLM(qs)), qs)
    md = results_markdown(summarize(records, "m", (0, 0)), run_red_team(db_path), None)
    assert "Execution accuracy: 100.0%" in md


def test_update_readme_replaces_only_marked_section(tmp_path, monkeypatch):
    import evaluation.run_eval as run_eval

    readme = tmp_path / "README.md"
    readme.write_text("intro\n<!-- EVAL:START -->\nold\n<!-- EVAL:END -->\noutro\n")
    monkeypatch.setattr(run_eval, "README", readme)
    run_eval.update_readme("NEW RESULTS")
    assert readme.read_text() == "intro\n<!-- EVAL:START -->\nNEW RESULTS\n<!-- EVAL:END -->\noutro\n"


def test_real_readme_has_markers():
    from talk2db.config import ROOT

    text = (ROOT / "README.md").read_text()
    assert "<!-- EVAL:START -->" in text and "<!-- EVAL:END -->" in text
