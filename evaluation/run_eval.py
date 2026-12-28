"""Measure execution accuracy of the full pipeline on evaluation/questions.jsonl.

For each question the app generates SQL (with up to N self-correction retries),
runs it read-only, and compares the result with the reference query's result
(see scoring.py). Needs an Anthropic API key, since it calls the model.

Usage:
    python -m evaluation.run_eval                  # all questions
    python -m evaluation.run_eval --limit 5        # quick smoke run
    python -m evaluation.run_eval --update-readme  # also write the numbers into README.md
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

from talk2db.config import ROOT, Settings
from talk2db.executor import run_query
from talk2db.llm import AnthropicLLM
from talk2db.pipeline import TalkToDB

from .red_team import gold_queries
from .red_team import run as run_red_team
from .scoring import results_match

OUT_DIR = Path(__file__).parent
README = ROOT / "README.md"


class OracleLLM:
    """Answers with the reference SQL. Used by --dry-run to check the harness itself
    (it should score 100%) without calling a real model or spending money."""

    model = "oracle (reference SQL)"
    input_tokens = output_tokens = 0

    def __init__(self, questions: list[dict]):
        self.by_question = {q["question"]: q["sql"] for q in questions}

    def complete(self, system: str, prompt: str, max_tokens: int = 2048, effort: str = "medium") -> str:
        question = prompt.rsplit("Question: ", 1)[-1].strip()
        return f"<sql>{self.by_question[question]}</sql>"


def evaluate(app: TalkToDB, questions: list[dict]) -> list[dict]:
    records = []
    for q in questions:
        gold = run_query(app.con, q["sql"], max_rows=10_000)
        answer = app.ask(q["question"], explain=False)
        correct = bool(answer.ok and results_match(gold.rows, answer.result.rows))
        rec = {
            "id": q["id"], "difficulty": q["difficulty"], "question": q["question"],
            "gold_sql": q["sql"], "pred_sql": answer.sql, "correct": correct,
            "attempts": len(answer.attempts),
            "first_try_ok": bool(answer.attempts) and answer.attempts[0].stage == "ok",
            "error": answer.error, "seconds": round(answer.elapsed_s, 2),
        }
        records.append(rec)
        mark = "PASS" if correct else "FAIL"
        print(f"[{mark}] #{q['id']:>2} ({q['difficulty']}, {rec['attempts']} attempt(s), {rec['seconds']}s) {q['question']}")
    return records


def summarize(records: list[dict], model: str, tokens: tuple[int, int]) -> dict:
    n = len(records)
    by_diff = {}
    for d in ("easy", "medium", "hard"):
        rs = [r for r in records if r["difficulty"] == d]
        if rs:
            by_diff[d] = {"correct": sum(r["correct"] for r in rs), "total": len(rs)}
    retried = [r for r in records if r["attempts"] > 1]
    return {
        "model": model,
        "date": time.strftime("%Y-%m-%d"),
        "questions": n,
        "correct": sum(r["correct"] for r in records),
        "accuracy": round(100 * sum(r["correct"] for r in records) / n, 1) if n else 0.0,
        "valid_sql_first_try": sum(r["first_try_ok"] for r in records),
        "fixed_by_retry": sum(1 for r in retried if r["correct"]),
        "by_difficulty": by_diff,
        "median_seconds": statistics.median(r["seconds"] for r in records) if records else 0,
        "input_tokens": tokens[0],
        "output_tokens": tokens[1],
    }


def results_markdown(s: dict, guard: dict, example: dict | None) -> str:
    diff = " · ".join(f"{d}: {v['correct']}/{v['total']}" for d, v in s["by_difficulty"].items())
    lines = [
        f"**Execution accuracy: {s['accuracy']}%** ({s['correct']}/{s['questions']} questions) "
        f"with `{s['model']}`, measured {s['date']}.",
        "",
        "| Metric | Result |",
        "|---|---|",
        f"| Correct answers (result matches the reference query) | {s['correct']}/{s['questions']} ({s['accuracy']}%) |",
        f"| By difficulty | {diff} |",
        f"| Valid, runnable SQL on the first try | {s['valid_sql_first_try']}/{s['questions']} |",
        f"| Questions rescued by the self-correction retry | {s['fixed_by_retry']} |",
        f"| Median time per question (SQL only) | {s['median_seconds']}s |",
        f"| Attack queries blocked by the validator | {guard['validator_blocked']}/{guard['attacks']} |",
        f"| Attack queries blocked by the read-only connection alone | {guard['executor_blocked']}/{guard['attacks']} |",
        f"| Legitimate queries wrongly blocked | {guard['gold_false_positives']}/{guard['gold_queries']} |",
    ]
    if example:
        lines += ["", f"Example from this run, question #{example['id']}: *{example['question']}*", "",
                  "```sql", example["pred_sql"], "```"]
    return "\n".join(lines)


def update_readme(markdown: str) -> None:
    text = README.read_text()
    new = re.sub(r"(<!-- EVAL:START -->\n).*?(\n<!-- EVAL:END -->)",
                 lambda m: m.group(1) + markdown + m.group(2), text, flags=re.S)
    if new == text:
        print("README markers not found or unchanged; README not updated.")
    else:
        README.write_text(new)
        print("README.md updated.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--update-readme", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="use the reference SQL instead of a model (harness check)")
    args = ap.parse_args(argv)

    settings = Settings()
    questions = gold_queries()[: args.limit]
    llm = OracleLLM(questions) if args.dry_run else AnthropicLLM(model=args.model or settings.model)
    app = TalkToDB(settings.db_path, llm, max_attempts=settings.max_attempts)

    records = evaluate(app, questions)
    summary = summarize(records, llm.model, (llm.input_tokens, llm.output_tokens))
    guard = run_red_team(settings.db_path)
    if args.dry_run:
        print(f"\nDry run: {summary['correct']}/{summary['questions']} (should be all of them).")
        return 0 if summary["correct"] == summary["questions"] else 1
    (OUT_DIR / "results.json").write_text(json.dumps({"summary": summary, "guardrails": guard, "records": records}, indent=2))

    hard_pass = [r for r in records if r["correct"] and r["difficulty"] == "hard"]
    md = results_markdown(summary, guard, hard_pass[0] if hard_pass else None)
    (OUT_DIR / "results.md").write_text(md + "\n")
    print("\n" + md)
    print(f"\nTokens used: {summary['input_tokens']:,} in / {summary['output_tokens']:,} out")
    if args.update_readme and args.limit is None:
        update_readme(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
