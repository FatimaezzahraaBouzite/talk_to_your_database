"""Runtime settings, read from environment variables (or Streamlit secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "insurance.db"


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    db_path: Path = field(default_factory=lambda: Path(os.environ.get("T2D_DB_PATH", DEFAULT_DB)))
    model: str = field(default_factory=lambda: os.environ.get("T2D_MODEL", "claude-opus-5-6"))
    max_rows: int = field(default_factory=lambda: _int("T2D_MAX_ROWS", 500))
    timeout_s: float = field(default_factory=lambda: float(os.environ.get("T2D_TIMEOUT_S", 5)))
    max_attempts: int = field(default_factory=lambda: _int("T2D_MAX_ATTEMPTS", 3))
    # Cost protection for a public demo
    max_questions_per_session: int = field(default_factory=lambda: _int("T2D_MAX_QUESTIONS_PER_SESSION", 15))
    max_questions_per_day: int = field(default_factory=lambda: _int("T2D_MAX_QUESTIONS_PER_DAY", 200))
    max_question_chars: int = field(default_factory=lambda: _int("T2D_MAX_QUESTION_CHARS", 300))
