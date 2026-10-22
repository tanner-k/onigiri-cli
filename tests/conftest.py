import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from eval_helpers import freeze, seed

from onigiri import db


@pytest.fixture(autouse=True)
def _onigiri_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Structural, not disciplinary: no test can reach the real ONIGIRI_HOME,
    even one that forgets to ask for it. `tmp_path` is function-scoped, so a
    test's own `home` fixture (see tests/test_cli.py) resolves to this same
    directory and just re-asserts what is already set — composition, not
    conflict."""
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))


@pytest.fixture
def conn(tmp_path) -> Iterator[sqlite3.Connection]:
    c = db.connect(tmp_path / "test.db")
    db.init_schema(c)
    yield c
    c.close()


@pytest.fixture
def snapshot(tmp_path: Path) -> Path:
    """A frozen small store, taken with ``oni backup``."""
    seed()
    return freeze(tmp_path)
