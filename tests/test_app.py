"""Smoke tests for the Streamlit UI using Streamlit's built-in test harness (no browser, no LLM)."""
from pathlib import Path

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


@pytest.fixture
def app(monkeypatch, db_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("T2D_DB_PATH", str(db_path))
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "streamlit_app.py"), default_timeout=30)
    at.run()
    assert not at.exception
    return at


def test_app_loads_and_shows_schema(app):
    assert app.title[0].value.endswith("Talk to Your Database")
    assert any("CREATE TABLE claims" in c.value for c in app.code)


def test_sandbox_blocks_delete(app):
    app.text_area[0].set_value("DELETE FROM claims")
    [b for b in app.button if b.label == "Run SQL"][0].click().run()
    assert any("Layer 1, validator: blocked" in w.value for w in app.warning)


def test_sandbox_layer2_blocks_when_validator_skipped(app):
    app.text_area[0].set_value("DROP TABLE claims")
    app.checkbox[0].check()
    [b for b in app.button if b.label == "Run SQL"][0].click().run()
    assert any("Layer 2, read-only connection: blocked" in e.value for e in app.error)


def test_sandbox_runs_select(app):
    app.text_area[0].set_value("SELECT COUNT(*) AS n FROM customers")
    [b for b in app.button if b.label == "Run SQL"][0].click().run()
    assert any("Layer 2, read-only connection: ran" in s.value for s in app.success)


def test_asking_without_key_explains_what_to_do(app):
    app.text_input(key="question").set_value("How many customers?")
    [b for b in app.button if b.label == "Run"][0].click().run()
    assert any("Add an API key" in e.value for e in app.error)


def test_full_question_flow_with_fake_model(monkeypatch, db_path):
    import talk2db.llm
    from talk2db.llm import ScriptedLLM

    replies = ["<sql>SELECT COUNT(*) AS customers FROM customers</sql>", "There are 2,000 customers."]
    monkeypatch.setattr(talk2db.llm, "AnthropicLLM", lambda **kw: ScriptedLLM(list(replies)))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("T2D_DB_PATH", str(db_path))
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "streamlit_app.py"), default_timeout=30)
    at.run()
    at.text_input(key="question").set_value("How many customers?")
    [b for b in at.button if b.label == "Run"][0].click().run()
    assert not at.exception
    assert any("2,000 customers" in s.value for s in at.success)
    assert any("SELECT COUNT(*) AS customers FROM customers" in c.value for c in at.code)
