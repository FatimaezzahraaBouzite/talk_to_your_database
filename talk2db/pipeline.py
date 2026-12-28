"""The end-to-end flow:

    question -> schema + examples -> LLM writes SQL -> validate -> run read-only
             -> (on failure: feed the error back and retry) -> table + explanation
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from .examples import select_examples
from .executor import QueryError, QueryResult, connect_readonly, run_query
from .guardrails import validate_sql
from .llm import LLM, LLMError, extract_sql
from .prompts import EXPLAIN_SYSTEM, SQL_SYSTEM, build_explain_prompt, build_sql_prompt
from .schema import Schema, describe


@dataclass
class Attempt:
    sql: str | None
    error: str | None = None
    stage: str = ""          # "parse", "validate", "execute" or "ok"


@dataclass
class Answer:
    question: str
    sql: str | None = None
    result: QueryResult | None = None
    explanation: str | None = None
    error: str | None = None
    attempts: list[Attempt] = field(default_factory=list)
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.result is not None and self.error is None


class TalkToDB:
    def __init__(self, db_path: str | Path, llm: LLM, max_attempts: int = 3,
                 max_rows: int = 500, timeout_s: float = 5.0, n_examples: int = 3):
        self.db_path = Path(db_path)
        self.llm = llm
        self.max_attempts = max_attempts
        self.max_rows = max_rows
        self.timeout_s = timeout_s
        self.n_examples = n_examples
        self.con: sqlite3.Connection = connect_readonly(self.db_path)
        self.schema: Schema = describe(self.con)
        self.schema_text = self.schema.to_prompt()

    def generate_sql(self, question: str) -> tuple[str | None, QueryResult | None, list[Attempt], str | None]:
        """Ask the model for SQL, validating and running it, retrying with feedback on failure."""
        examples = select_examples(question, k=self.n_examples)
        feedback: list[tuple[str, str]] = []
        attempts: list[Attempt] = []
        for _ in range(self.max_attempts):
            prompt = build_sql_prompt(question, self.schema_text, examples, feedback)
            reply = self.llm.complete(SQL_SYSTEM, prompt, max_tokens=4096, effort="medium")
            sql, cannot = extract_sql(reply)
            if cannot:
                attempts.append(Attempt(None, cannot, "parse"))
                return None, None, attempts, cannot
            if not sql:
                attempts.append(Attempt(None, "No SQL found in the model's reply.", "parse"))
                feedback.append(("(none)", "Reply did not contain a query inside <sql></sql> tags."))
                continue
            check = validate_sql(sql, self.schema.table_names)
            if not check.ok:
                attempts.append(Attempt(sql, check.reason, "validate"))
                feedback.append((sql, f"Rejected by the safety validator: {check.reason}"))
                continue
            try:
                result = run_query(self.con, check.sql, self.max_rows, self.timeout_s)
            except QueryError as e:
                attempts.append(Attempt(check.sql, str(e), "execute"))
                feedback.append((check.sql, f"SQLite error: {e}"))
                continue
            attempts.append(Attempt(check.sql, None, "ok"))
            return check.sql, result, attempts, None
        last = attempts[-1].error if attempts else "unknown error"
        return None, None, attempts, f"Couldn't produce a working query after {len(attempts)} attempt(s). Last error: {last}"

    def explain(self, question: str, sql: str, result: QueryResult) -> str:
        prompt = build_explain_prompt(question, sql, result.columns, result.rows, len(result.rows), result.truncated)
        return self.llm.complete(EXPLAIN_SYSTEM, prompt, max_tokens=1024, effort="low").strip()

    def ask(self, question: str, explain: bool = True) -> Answer:
        start = time.perf_counter()
        answer = Answer(question=question)
        try:
            sql, result, attempts, error = self.generate_sql(question)
            answer.sql, answer.result, answer.attempts, answer.error = sql, result, attempts, error
            if result is not None and explain:
                answer.explanation = self.explain(question, sql, result)
        except LLMError as e:
            answer.error = str(e)
        answer.elapsed_s = time.perf_counter() - start
        return answer
