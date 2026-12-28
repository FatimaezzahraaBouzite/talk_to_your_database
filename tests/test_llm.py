from types import SimpleNamespace

import pytest

from talk2db.llm import AnthropicLLM, LLMError, extract_sql


@pytest.mark.parametrize("text,expected", [
    ("<sql>SELECT 1</sql>", "SELECT 1"),
    ("Sure!\n<sql>\nSELECT *\nFROM claims\n</sql>\nDone", "SELECT *\nFROM claims"),
    ("```sql\nSELECT 2\n```", "SELECT 2"),
    ("SELECT 3", "SELECT 3"),
    ("with x as (select 1) select * from x", "with x as (select 1) select * from x"),
])
def test_extract_sql(text, expected):
    assert extract_sql(text) == (expected, None)


def test_extract_cannot_answer():
    assert extract_sql("<cannot_answer>No weather table</cannot_answer>") == (None, "No weather table")


def test_extract_nothing():
    assert extract_sql("I am not sure.") == (None, None)


class FakeMessages:
    def __init__(self, response):
        self.response, self.kwargs = response, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def fake_client(response):
    msgs = FakeMessages(response)
    return SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs)), msgs


def response(text="<sql>SELECT 1</sql>", stop="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop, usage=SimpleNamespace(input_tokens=100, output_tokens=20),
    )


def test_anthropic_request_shape_and_text_extraction():
    client, msgs = fake_client(response())
    llm = AnthropicLLM(model="claude-opus-5-6", client=client)
    out = llm.complete("sys", "prompt", max_tokens=123, effort="low")
    assert out == "<sql>SELECT 1</sql>"
    k = msgs.kwargs
    assert k["model"] == "claude-opus-5-6" and k["system"] == "sys" and k["max_tokens"] == 123
    assert k["messages"] == [{"role": "user", "content": "prompt"}]
    assert k["output_config"] == {"effort": "low"}
    assert k["fallbacks"] == "default" and k["betas"] == ["server-side-fallback-2026-07-01"]
    assert (llm.input_tokens, llm.output_tokens) == (100, 20)


def test_models_without_fallbacks_use_plain_endpoint():
    client, msgs = fake_client(response())
    AnthropicLLM(model="claude-haiku-5-5", client=client).complete("s", "p")
    assert "fallbacks" not in msgs.kwargs


def test_refusal_raises():
    client, _ = fake_client(response(stop="refusal"))
    with pytest.raises(LLMError, match="declined"):
        AnthropicLLM(client=client).complete("s", "p")


def test_empty_reply_raises():
    client, _ = fake_client(response(text="  "))
    with pytest.raises(LLMError, match="no text"):
        AnthropicLLM(client=client).complete("s", "p")
