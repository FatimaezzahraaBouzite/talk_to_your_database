import pytest

from talk2db.llm import LLMError, ScriptedLLM
from talk2db.pipeline import TalkToDB


def sql(q: str) -> str:
    return f"Here you go:\n<sql>\n{q}\n</sql>"


def test_happy_path(db_path):
    llm = ScriptedLLM([sql("SELECT COUNT(*) AS n FROM customers"), "We have 2,000 customers."])
    answer = TalkToDB(db_path, llm).ask("How many customers do we have?")
    assert answer.ok
    assert answer.result.rows == [(2000,)]
    assert answer.explanation == "We have 2,000 customers."
    assert [a.stage for a in answer.attempts] == ["ok"]


def test_prompt_contains_schema_examples_and_question(db_path):
    llm = ScriptedLLM([sql("SELECT 1"), "ok"])
    TalkToDB(db_path, llm).ask("How many claims are open?")
    system, prompt = llm.calls[0]
    assert "read-only" in system
    assert "<schema>" in prompt and "CREATE TABLE claims" in prompt
    assert "<examples>" in prompt and prompt.count("Question:") == 4  # 3 examples + the question
    assert prompt.rstrip().endswith("How many claims are open?")


def test_self_corrects_after_sql_error(db_path):
    llm = ScriptedLLM([
        sql("SELECT COUNT(*) FROM claim"),           # wrong table name -> validator
        sql("SELECT COUNT(claimz) FROM claims"),     # wrong column -> SQLite error
        sql("SELECT COUNT(*) FROM claims"),
        "There are 1,550 claims.",
    ])
    answer = TalkToDB(db_path, llm).ask("How many claims?")
    assert answer.ok
    assert [a.stage for a in answer.attempts] == ["validate", "execute", "ok"]
    retry_prompt = llm.calls[2][1]
    assert "Unknown or disallowed table(s): claim" in retry_prompt
    assert "no such column" in retry_prompt


def test_unsafe_sql_from_model_is_never_executed(db_path):
    llm = ScriptedLLM([sql("DELETE FROM claims")] * 3)
    app = TalkToDB(db_path, llm, max_attempts=3)
    answer = app.ask("Delete all the claims")
    assert not answer.ok
    assert all(a.stage == "validate" for a in answer.attempts)
    assert "Forbidden operation: DELETE" in answer.error or "Only SELECT" in answer.error
    assert app.con.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 1550


def test_cannot_answer_is_passed_through(db_path):
    llm = ScriptedLLM(["<cannot_answer>The database has no weather data.</cannot_answer>"])
    answer = TalkToDB(db_path, llm).ask("Will it rain tomorrow?")
    assert not answer.ok
    assert answer.error == "The database has no weather data."
    assert len(llm.calls) == 1  # no retries, no explanation call


def test_reply_without_sql_triggers_retry(db_path):
    llm = ScriptedLLM(["I think you want the count.", sql("SELECT 1 AS x"), "One."])
    answer = TalkToDB(db_path, llm).ask("anything")
    assert answer.ok and [a.stage for a in answer.attempts] == ["parse", "ok"]


def test_gives_up_after_max_attempts(db_path):
    llm = ScriptedLLM([sql("SELECT nope FROM claims")] * 2)
    answer = TalkToDB(db_path, llm, max_attempts=2).ask("q")
    assert not answer.ok and "after 2 attempt(s)" in answer.error


def test_llm_errors_become_friendly_messages(db_path):
    class Broken:
        def complete(self, *a, **k):
            raise LLMError("Could not reach the model API.")
    answer = TalkToDB(db_path, Broken()).ask("q")
    assert answer.error == "Could not reach the model API."


def test_explain_skipped_when_disabled(db_path):
    llm = ScriptedLLM([sql("SELECT 1")])
    answer = TalkToDB(db_path, llm).ask("q", explain=False)
    assert answer.ok and answer.explanation is None


def test_explanation_prompt_includes_result_rows(db_path):
    llm = ScriptedLLM([sql("SELECT product, COUNT(*) AS n FROM policies GROUP BY product"), "..."])
    TalkToDB(db_path, llm).ask("Policies per product?")
    explain_prompt = llm.calls[1][1]
    assert "<result>" in explain_prompt and "Auto |" in explain_prompt
