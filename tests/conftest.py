import sqlite3
from collections.abc import Iterator

import pytest

from onigiri import db


@pytest.fixture
def conn(tmp_path) -> Iterator[sqlite3.Connection]:
    c = db.connect(tmp_path / "test.db")
    db.init_schema(c)
    yield c
    c.close()
