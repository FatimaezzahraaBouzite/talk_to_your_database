"""Streamlit front end: ask a question in plain English, see the SQL, the table and an explanation."""
from __future__ import annotations

import datetime as dt
import os
import threading

import pandas as pd
import streamlit as st

from talk2db.config import Settings
from talk2db.executor import QueryError, connect_readonly, run_query
from talk2db.guardrails import validate_sql
from talk2db.llm import AnthropicLLM
from talk2db.pipeline import TalkToDB
from talk2db.sample_data import build as build_sample_db
from talk2db.schema import describe

st.set_page_config(page_title="Talk to Your Database", page_icon="🗄️", layout="wide")

# Streamlit secrets -> environment, so the rest of the code only reads os.environ.
try:
    for key in ("ANTHROPIC_API_KEY", "T2D_MODEL", "T2D_MAX_QUESTIONS_PER_SESSION", "T2D_MAX_QUESTIONS_PER_DAY", "T2D_REPO_URL"):
        if key in st.secrets and key not in os.environ:
            os.environ[key] = str(st.secrets[key])
except FileNotFoundError:
    pass  # no secrets file locally; environment variables still work

settings = Settings()
if not settings.db_path.exists():
    build_sample_db(settings.db_path)

EXAMPLE_QUESTIONS = [
    "Which 5 cities have the most customers?",
    "What is the loss ratio by product?",
    "How many claims were filed each month in 2025?",
    "Which agent manages the most premium on active policies?",
    "What share of claims were denied, by peril?",
    "Delete all the claims",  # shows the guardrails
]


@st.cache_resource
def schema_text() -> str:
    return describe(settings.db_path).to_prompt()


@st.cache_resource
def daily_counter() -> dict:
    """Shared across all visitors of this server process: caps total spend per day."""
    return {"day": dt.date.today(), "count": 0, "lock": threading.Lock()}


def take_daily_slot() -> bool:
    c = daily_counter()
    with c["lock"]:
        if c["day"] != dt.date.today():
            c["day"], c["count"] = dt.date.today(), 0
        if c["count"] >= settings.max_questions_per_day:
            return False
        c["count"] += 1
        return True


def get_app(api_key: str | None) -> TalkToDB:
    cache_key = (api_key or "env", settings.model)
    if st.session_state.get("app_key") != cache_key:
        llm = AnthropicLLM(model=settings.model, api_key=api_key)
        st.session_state.app = TalkToDB(settings.db_path, llm, max_attempts=settings.max_attempts,
                                        max_rows=settings.max_rows, timeout_s=settings.timeout_s)
        st.session_state.app_key = cache_key
    return st.session_state.app


st.session_state.setdefault("questions_used", 0)

# ---------- sidebar ----------
with st.sidebar:
    st.header("About")
    st.markdown(
        "Ask questions about a **synthetic Canadian insurance database** "
        "(customers, policies, vehicles, claims, agents). The app writes SQL with an LLM, "
        "checks it is read-only, runs it, and explains the result.\n\n"
        "**Safety:** generated SQL is parsed and rejected unless it is a single SELECT, "
        "and the database connection itself is read-only."
    )
    server_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    visitor_key = None
    if not server_key:
        st.warning("No API key is configured on this server.")
        visitor_key = st.text_input("Use your own Anthropic API key", type="password",
                                    help="Used only for this browser session; never stored.") or None
    remaining = settings.max_questions_per_session - st.session_state.questions_used
    st.caption(f"Model: `{settings.model}` · Questions left this session: {max(remaining, 0)}")
    repo_url = os.environ.get("T2D_REPO_URL")
    if repo_url:
        st.markdown(f"[Source code on GitHub]({repo_url})")
    st.caption("Built with Python, SQLite, sqlglot, Streamlit and Claude.")

st.title("🗄️ Talk to Your Database")
st.caption("Plain English in, safe SQL out.")

tab_ask, tab_sandbox, tab_schema = st.tabs(["Ask a question", "Try to break it", "Database schema"])

# ---------- ask ----------
with tab_ask:
    cols = st.columns(3)
    for i, q in enumerate(EXAMPLE_QUESTIONS):
        if cols[i % 3].button(q, key=f"ex{i}", use_container_width=True):
            st.session_state.question = q

    question = st.text_input("Your question", key="question",
                             placeholder="e.g. Which province has the highest average premium?",
                             max_chars=settings.max_question_chars)
    run = st.button("Run", type="primary")

    if run and question.strip():
        if not (server_key or visitor_key):
            st.error("Add an API key in the sidebar to ask questions. The 'Try to break it' tab works without one.")
        elif st.session_state.questions_used >= settings.max_questions_per_session:
            st.error("You've reached the question limit for this demo session. Thanks for trying it!")
        elif not visitor_key and not take_daily_slot():
            st.error("The demo has reached its daily question limit. The 'Try to break it' tab still works.")
        else:
            st.session_state.questions_used += 1
            with st.spinner("Writing SQL, checking it and running it..."):
                answer = get_app(visitor_key).ask(question.strip())
            st.session_state.last_answer = answer

    answer = st.session_state.get("last_answer")
    if answer is not None:
        if answer.ok:
            if answer.explanation:
                st.success(answer.explanation)
            left, right = st.columns([2, 3])
            with left:
                st.markdown("**Generated SQL**")
                st.code(answer.sql, language="sql")
                st.markdown("✅ single SELECT · ✅ known tables only · ✅ read-only connection")
                st.caption(f"{answer.elapsed_s:.1f}s · {len(answer.attempts)} attempt(s)")
            with right:
                res = answer.result
                st.markdown(f"**Result** ({len(res.rows)}{'+' if res.truncated else ''} rows)")
                st.dataframe(pd.DataFrame(res.rows, columns=res.columns), use_container_width=True, hide_index=True)
        else:
            st.error(answer.error or "Something went wrong.")
        if len(answer.attempts) > 1 or not answer.ok:
            with st.expander("What happened behind the scenes"):
                for n, a in enumerate(answer.attempts, 1):
                    st.markdown(f"**Attempt {n}** · {a.stage}" + (f" · {a.error}" if a.error else ""))
                    if a.sql:
                        st.code(a.sql, language="sql")

# ---------- sandbox ----------
with tab_sandbox:
    st.markdown(
        "Type any SQL and see the two safety layers at work. This tab doesn't call the LLM, so it's free to use. "
        "Try `DROP TABLE claims`, `SELECT 1; DELETE FROM claims`, or `SELECT readfile('/etc/passwd')`."
    )
    sql = st.text_area("SQL", value="DELETE FROM claims WHERE status = 'open'", height=120)
    skip_validator = st.checkbox("Skip layer 1 (the validator) and send it straight to the read-only connection")
    if st.button("Run SQL"):
        con = connect_readonly(settings.db_path)
        tables = describe(con).table_names
        check = validate_sql(sql, tables)
        if check.ok:
            st.info("Layer 1, validator: allowed (single read-only SELECT).")
        else:
            st.warning(f"Layer 1, validator: blocked. {check.reason}")
        if check.ok or skip_validator:
            try:
                res = run_query(con, check.sql if check.ok else sql, settings.max_rows, settings.timeout_s)
                st.success(f"Layer 2, read-only connection: ran ({len(res.rows)} rows, {res.elapsed_ms:.0f} ms).")
                st.dataframe(pd.DataFrame(res.rows, columns=res.columns), use_container_width=True, hide_index=True)
            except QueryError as e:
                st.error(f"Layer 2, read-only connection: blocked. {e}")
        con.close()

# ---------- schema ----------
with tab_schema:
    st.markdown("This is exactly the schema description the LLM sees (plus a few examples picked for each question).")
    st.code(schema_text(), language="sql")
