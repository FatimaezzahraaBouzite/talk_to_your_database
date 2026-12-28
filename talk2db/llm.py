"""LLM clients. The pipeline depends only on the small `LLM` protocol, so any
provider can be plugged in; tests use a scripted fake."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol


class LLMError(RuntimeError):
    """The model call failed or returned no usable text."""


class LLM(Protocol):
    def complete(self, system: str, prompt: str, max_tokens: int = 2048, effort: str = "medium") -> str: ...


# Models that accept the server-side refusal fallback parameter.
_FALLBACK_MODELS = {
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-6", "claude-opus-5-5",
    "claude-opus-5", "claude-sonnet-5-6", "claude-sonnet-5-5",
}


@dataclass
class AnthropicLLM:
    """Claude via the official Anthropic SDK.

    Credentials come from the environment (ANTHROPIC_API_KEY), unless an
    explicit api_key is passed (used by the Streamlit app for a visitor's own key).
    """

    model: str = "claude-opus-5-6"
    api_key: str | None = None
    timeout_s: float = 60.0
    client: object = field(default=None, repr=False)
    input_tokens: int = 0
    output_tokens: int = 0

    def __post_init__(self) -> None:
        if self.client is None:
            import anthropic

            kwargs = {"timeout": self.timeout_s, "max_retries": 2}
            if self.api_key:
                kwargs["api_key"] = self.api_key
            self.client = anthropic.Anthropic(**kwargs)

    def complete(self, system: str, prompt: str, max_tokens: int = 2048, effort: str = "medium") -> str:
        import anthropic

        params = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort},
        )
        try:
            if self.model in _FALLBACK_MODELS:
                # If a safety classifier declines, the API retries on a fallback model in the same call.
                response = self.client.beta.messages.create(
                    **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                response = self.client.messages.create(**params)
        except anthropic.AuthenticationError as e:
            raise LLMError("The API key was rejected. Check ANTHROPIC_API_KEY.") from e
        except anthropic.RateLimitError as e:
            raise LLMError("The model is rate limited right now. Try again in a minute.") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Model API error ({e.status_code}).") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Could not reach the model API.") from e

        usage = getattr(response, "usage", None)
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0
        if response.stop_reason == "refusal":
            raise LLMError("The model declined to answer this question.")
        text = "".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", "") == "text")
        if not text.strip():
            raise LLMError(f"The model returned no text (stop reason: {response.stop_reason}).")
        return text


@dataclass
class ScriptedLLM:
    """Returns canned responses in order. Used in tests and offline demos."""

    responses: list[str]
    calls: list[tuple[str, str]] = field(default_factory=list)

    def complete(self, system: str, prompt: str, max_tokens: int = 2048, effort: str = "medium") -> str:
        self.calls.append((system, prompt))
        if not self.responses:
            raise LLMError("ScriptedLLM ran out of responses.")
        return self.responses.pop(0)


_SQL_TAG = re.compile(r"<sql>\s*(.*?)\s*</sql>", re.S | re.I)
_SQL_FENCE = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)
_CANNOT = re.compile(r"<cannot_answer>\s*(.*?)\s*</cannot_answer>", re.S | re.I)


def extract_sql(text: str) -> tuple[str | None, str | None]:
    """Return (sql, cannot_answer_reason) parsed from a model reply."""
    if m := _CANNOT.search(text):
        return None, m.group(1).strip() or "The question can't be answered from this database."
    if m := _SQL_TAG.search(text):
        return m.group(1).strip(), None
    if m := _SQL_FENCE.search(text):
        return m.group(1).strip(), None
    stripped = text.strip()
    if re.match(r"(?is)^(select|with)\b", stripped):
        return stripped, None
    return None, None
