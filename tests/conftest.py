import shutil
from pathlib import Path

import pytest

from talk2db.sample_data import build


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    """A fresh copy of the sample database for the test session."""
    return build(tmp_path_factory.mktemp("db") / "insurance.db")


@pytest.fixture
def writable_copy(db_path, tmp_path) -> Path:
    dst = tmp_path / "copy.db"
    shutil.copy(db_path, dst)
    return dst
