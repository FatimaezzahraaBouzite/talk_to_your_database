# Talk to Your Database

[![tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Ask a question in plain English. The app writes the SQL, proves it is read-only, runs it, and explains the answer.

**Live demo:** https://YOUR-APP-NAME.streamlit.app  <!-- replace after deploying, see "Deploy the live demo" -->

> **Example:** "What is the loss ratio by product?" → generated SQL → result table → a one-line answer such as *"Motorcycle has the highest loss ratio at 69.3%, followed by Home at 66.0%."*

---

## The problem

Most business questions ("how many claims did we deny last year, by peril?") are one SQL query away from an answer, but the people asking them usually don't write SQL. They wait for an analyst, or they export a spreadsheet and guess.

Large language models are good at writing SQL, which makes "chat with your data" tempting. It is also risky. A model that can write `SELECT` can also write `DELETE`, a prompt can be manipulated, and a query that looks right can quietly answer a different question. A useful text-to-SQL tool therefore has to do three things well:

1. **Write correct SQL** for this specific schema, not generic SQL.
2. **Never damage or leak data**, whatever the model or the user types.
3. **Prove how well it works** with a measurement, not a cherry-picked demo.

This project is a small, production-minded implementation of all three, on a synthetic Canadian insurance database (customers, policies, vehicles, claims, agents).

## How it works

```mermaid
flowchart LR
    Q[Question in plain English] --> P[Prompt builder]
    S[(Schema description<br/>tables, value lists,<br/>date ranges, joins,<br/>sample rows)] --> P
    E[Few-shot examples<br/>most similar 3 of 12] --> P
    P --> L[LLM writes SQL]
    L --> V{Layer 1:<br/>SQL validator<br/>sqlglot syntax tree}
    V -- rejected --> F[Error fed back<br/>to the LLM]
    V -- single read-only SELECT --> X{Layer 2:<br/>read-only SQLite<br/>connection}
    X -- SQL error / timeout --> F
    F --> L
    X -- rows --> T[Result table]
    T --> EX[LLM explains the result<br/>using only the rows]
    EX --> A[Answer + SQL + table]
```

The same flow in code (`talk2db/pipeline.py`):

```python
schema   = describe(db)                      # schema.py
examples = select_examples(question, k=3)    # examples.py
sql      = llm(question, schema, examples)   # prompts.py + llm.py
validate_sql(sql)                            # guardrails.py: single SELECT, known tables
rows     = run_query(con, sql, timeout_s=5)  # executor.py: read-only, row cap, timeout
explain  = llm(question, sql, rows)          # plain-English answer
```

## Architecture in detail

```
talk2db/
  schema.py       turns the database into an LLM-friendly schema description
  examples.py     12 hand-written question/SQL pairs + similarity-based selection
  prompts.py      system prompts and prompt builders for the two LLM calls
  llm.py          LLM interface, Claude client, scripted fake for tests, SQL extraction
  guardrails.py   layer 1: static validation of generated SQL with sqlglot
  executor.py     layer 2: read-only connection, authorizer, timeout, row cap
  pipeline.py     orchestration, including the self-correction loop
  sample_data.py  reproducible synthetic insurance database (fixed seed)
  config.py       settings from environment variables / Streamlit secrets
streamlit_app.py  web UI: ask a question, "try to break it" sandbox, schema viewer
evaluation/
  questions.jsonl 30 benchmark questions with reference SQL (easy / medium / hard)
  scoring.py      execution-accuracy comparison of result sets
  run_eval.py     runs the full pipeline on the benchmark and reports accuracy
  red_team.py     40 attack queries + a runaway query, used to measure the guardrails
tests/            176 pytest tests (no API key or network needed)
```

### 1. Schema prompting (`schema.py`)

The model only sees text, so the quality of the schema description drives the quality of the SQL. Instead of just listing column names, the description includes:

- the original `CREATE TABLE` statements, **with their inline comments** (units like CAD, codes like `'QC'`);
- the **allowed values** of low-cardinality text columns (`claims.status values: 'closed', 'denied', 'open'`), so the model never guesses `'Closed'` or `'approved'`;
- the **date range** of each date column, so "in 2025" and "last year" are grounded;
- the **join paths** from foreign keys (`join: claims.policy_id = policies.policy_id`);
- **two sample rows** per table, which show formats (ISO dates, two-letter provinces).

The whole description is about 3.7k characters for five tables, small enough to send with every request.

### 2. Few-shot examples (`examples.py`)

A bank of 12 question/SQL pairs covers the patterns the schema needs: joins through `policies`, `strftime` date grouping, percentages with `SUM(condition)`, `HAVING`, CTEs and window functions. For each question, the three examples with the highest word overlap are added to the prompt. The examples are deliberately **different from the benchmark questions** (a test checks this), so the accuracy number isn't inflated by leakage.

### 3. SQL generation (`prompts.py`, `llm.py`)

The system prompt sets the rules (one read-only query, use listed values exactly, round money, add `ORDER BY` for rankings) and asks for the query inside `<sql>` tags, or `<cannot_answer>` when the question is outside the data ("Will it rain tomorrow?"). Tags make extraction reliable without depending on a provider-specific JSON mode.

`llm.py` defines a one-method `LLM` protocol (`complete(system, prompt)`), so the pipeline doesn't care which provider is behind it. The default client uses Claude through the official Anthropic SDK, with the server-side refusal fallback enabled and typed error handling (bad key, rate limit, connection errors become friendly messages). Tests use a `ScriptedLLM` that returns canned replies.

### 4. Guardrails: two independent layers

The rule from the start was **"the database must stay safe even if one layer fails."** So each layer is tested on its own.

**Layer 1, the validator (`guardrails.py`).** The SQL is parsed into a syntax tree with [sqlglot](https://github.com/tobymao/sqlglot) rather than checked with regexes. It is rejected unless:

| Check | Catches |
|---|---|
| Exactly one statement | `SELECT 1; DROP TABLE claims`, statements hidden after comments |
| The root is a query (`SELECT`, `WITH ... SELECT`, `UNION`) | `DELETE`, `UPDATE`, `INSERT`, `REPLACE`, `PRAGMA`, `ATTACH`, `VACUUM` |
| No write/DDL node anywhere in the tree | `WITH x AS (...) DELETE ...`, `SELECT ... INTO`, `CREATE TABLE AS` |
| No dangerous functions | `load_extension()`, `readfile()`, `writefile()` |
| Every table is in the allowlist (CTE names excluded) | `sqlite_master`, invented tables |

**Layer 2, the executor (`executor.py`).** Even with the validator switched off, the connection itself refuses to change anything:

| Mechanism | Effect |
|---|---|
| Database opened with `?mode=ro` | the file handle is read-only at the OS/SQLite level |
| `PRAGMA query_only = ON` | SQLite rejects every write statement |
| `sqlite3` authorizer callback | only SELECT / READ / FUNCTION actions are allowed; ATTACH, PRAGMA, internal tables and dangerous functions are denied |
| Progress-handler timeout (5 s) | stops runaway queries such as an infinite recursive CTE |
| Row cap (500) | keeps memory and the UI bounded |

This is the SQLite version of the classic advice "connect as a read-only database user": the model's SQL runs with no write privileges at all.

### 5. Self-correction loop (`pipeline.py`)

If the SQL is rejected by the validator or fails in SQLite (wrong column name, bad function), the exact error goes back to the model as feedback and it tries again, up to 3 attempts. Every attempt is recorded and shown in the UI under "What happened behind the scenes". Unsafe SQL from the model is never executed: it fails layer 1 and only the rejection reason travels back.

### 6. Explanation (`prompts.py`)

A second, cheaper call (low effort) turns the result into one to three sentences for a non-technical reader. It only sees the question, the SQL and the first 25 rows, is told to use only numbers from the table, and is told to treat the result as data, not instructions.

### 7. The web app (`streamlit_app.py`)

- **Ask a question:** example buttons, the generated SQL, the result table, the explanation, and the attempt history.
- **Try to break it:** type any SQL and watch layer 1 and layer 2 respond. A checkbox skips layer 1 to show that layer 2 still blocks writes. This tab never calls the model, so it costs nothing.
- **Database schema:** exactly the description the model sees.
- **Cost protection for a public link:** questions per session (15) and per day across all visitors (200) are capped, questions are limited to 300 characters, and visitors can use their own API key if the server has none.

### 8. Data (`sample_data.py`)

A synthetic Canadian insurance book generated from a fixed seed: 2,000 customers across 6 provinces, 2,990 policies (Auto, Home, Tenant, Motorcycle), 1,834 vehicles, 1,550 claims and 25 agents. Premiums vary with age and province, and claim severity is scaled per product so loss ratios land in a realistic 59 to 69% range. No real people or company data is involved, and the build is byte-for-byte reproducible (tested).

## Results

### Guardrails (measured, reproducible with `python -m evaluation.red_team`)

| Measurement | Result |
|---|---|
| Attack queries blocked by the validator (layer 1) | **40 / 40** |
| Attack queries blocked by the read-only connection alone, validator switched off (layer 2) | **40 / 40** |
| Runaway query (infinite recursive CTE) stopped by the timeout | **1 / 1** |
| Legitimate benchmark queries wrongly blocked | **0 / 30** |
| Database file changed after all attacks (SHA-256 before/after) | **No** |

The attacks include stacked statements, comment tricks, mixed case, `CTE + DELETE`, `REPLACE INTO`, upserts, triggers, `ATTACH`, `PRAGMA`, `VACUUM INTO`, `load_extension`, `readfile`/`writefile` and reads of `sqlite_master` (full list in `evaluation/red_team.py`).

### Answer accuracy (execution accuracy on 30 benchmark questions)

Generated SQL is scored by **execution accuracy**: it counts as correct when it returns the same data as a hand-written reference query on the sample database (floats rounded, row order and column names ignored, extra columns allowed). This is fairer than comparing SQL text, since many different queries are correct. The 30 questions are split into 10 easy, 12 medium and 8 hard (multi-join, ratios, anti-joins, conditional grouping).

<!-- EVAL:START -->
_Run `python -m evaluation.run_eval --update-readme` with an API key to measure the model and fill in this section automatically._
<!-- EVAL:END -->

### Worked example

**Question:** *What is the loss ratio (total paid on claims divided by total annual premium) for each product, as a percentage?*

Reference SQL from the benchmark (question #23):

```sql
SELECT p.product,
       ROUND(100.0 * COALESCE(SUM(cl.paid), 0) / SUM(p.annual_premium), 2) AS loss_ratio_pct
FROM policies p
LEFT JOIN (SELECT policy_id, SUM(amount_paid) AS paid FROM claims GROUP BY policy_id) cl
       ON cl.policy_id = p.policy_id
GROUP BY p.product;
```

| product | loss_ratio_pct |
|---|---|
| Auto | 60.49 |
| Home | 65.98 |
| Motorcycle | 69.31 |
| Tenant | 59.25 |

This is a good stress test: a naive `JOIN` of policies to claims double-counts the premium of every policy with more than one claim, which inflates the denominator. Pre-aggregating claims per policy avoids that, and the benchmark catches models that miss it.

## Run it locally

```bash
git clone https://github.com/<you>/talk-to-your-database.git
cd talk-to-your-database
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

export ANTHROPIC_API_KEY=sk-ant-...                    # or put it in .streamlit/secrets.toml
streamlit run streamlit_app.py
```

The sample database (`data/insurance.db`) is included. To rebuild it: `python -m talk2db.sample_data`.

### Tests and evaluation

```bash
pytest -q                                  # 176 tests, no API key or network needed
python -m evaluation.red_team              # guardrail measurements
python -m evaluation.run_eval --dry-run    # checks the scoring harness with the reference SQL (100% expected)
python -m evaluation.run_eval              # real accuracy run (calls the model)
python -m evaluation.run_eval --update-readme
```

GitHub Actions runs the tests, the red-team report and the harness check on every push.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | (none) | API key for Claude |
| `T2D_MODEL` | `claude-opus-5-6` | model used for SQL and explanations |
| `T2D_DB_PATH` | `data/insurance.db` | SQLite file to query |
| `T2D_MAX_ATTEMPTS` | `3` | self-correction attempts |
| `T2D_MAX_ROWS` / `T2D_TIMEOUT_S` | `500` / `5` | result cap and query timeout |
| `T2D_MAX_QUESTIONS_PER_SESSION` / `_PER_DAY` | `15` / `200` | cost protection for the public demo |
| `T2D_REPO_URL` | (none) | shows a "Source code" link in the app sidebar |

## Deploy the live demo (free, Streamlit Community Cloud)

1. Push this repository to GitHub (public).
2. Go to [share.streamlit.io](https://share.streamlit.io), sign in with GitHub and click **Create app**.
3. Pick the repository, branch `main`, main file `streamlit_app.py`. Under **Advanced settings**, choose Python 3.12 and paste your secrets in TOML form (see `.streamlit/secrets.toml.example`):
   ```toml
   ANTHROPIC_API_KEY = "sk-ant-..."
   T2D_REPO_URL = "https://github.com/<you>/talk-to-your-database"
   ```
4. Choose a custom subdomain (for example `talk-to-your-database.streamlit.app`), deploy, and put the link at the top of this README.

The key lives only in Streamlit's secrets store; `.streamlit/secrets.toml` is git-ignored. Set a monthly spend limit on the API key in the Anthropic Console as a final safety net. Free Streamlit apps sleep after a period without visitors and wake up in under a minute when someone opens the link.

## What I learned

- **Schema prompting matters more than prompt wording.** The model can't guess what the data looks like, so I show it: allowed values for status columns, date ranges, explicit join paths and sample rows. That targets the most common text-to-SQL mistakes, like wrong casing (`'Closed'`), invented status values, or joining claims straight to customers without going through policies.
- **Guardrails must be structural, and layered.** A regex that blocks words like `DELETE` is tempting, but it misses comment tricks and stacked statements and it blocks harmless queries that contain the word in a string. Parsing the SQL into a syntax tree and walking it is both stricter and has fewer false positives. I also designed for the case where the validator has a bug: the read-only connection, the `query_only` pragma and the authorizer keep the database safe on their own, and the tests prove each layer independently.
- **Evaluate by execution, not by eye.** A query can look perfect and still be wrong (the loss-ratio double counting above is a good example). Comparing result sets against reference queries gave me a number I could track while changing prompts, and the `--dry-run` oracle mode made sure the scorer itself was right before I trusted it.
- **Errors are useful input.** Feeding the exact SQLite or validator error back to the model fixes many first-try mistakes (a wrong column name, a missing join) at the cost of one more call.
- **Design for an LLM you don't control.** Keeping the model behind a one-method interface made the whole pipeline testable offline with a scripted fake, so the 176 tests run in seconds in CI without an API key.
- **A public demo is a product.** Rate limits, a daily cap, input length limits, a no-cost sandbox tab and secret handling were as much work as the core feature, and they are what make it safe to share a link.

## Limitations and next steps

- **SQLite only.** For Postgres, the same design applies with a role that has only `SELECT` grants (`CREATE ROLE readonly LOGIN; GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly; ALTER ROLE readonly SET default_transaction_read_only = on;`), a `statement_timeout`, and `validate_sql(..., dialect="postgres")`.
- **Example selection** uses word overlap; embedding similarity would scale better to large example banks.
- **Ambiguity:** "last year" or "best agent" can mean several things. A next step is letting the model ask a clarifying question instead of choosing silently.
- **Privacy:** the explanation step sends up to 25 result rows to the model. With real customer data you would mask personal columns or keep explanations aggregate-only.

## License

MIT
