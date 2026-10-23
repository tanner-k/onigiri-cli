import sqlite3

import pytest

from onigiri import keys

NOW = "2026-08-03T12:00:00"


def test_now_is_iso_seconds() -> None:
    v = keys.now()
    assert len(v) == 19 and v[10] == "T"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Ship v1.0!", "ship-v1-0"),
        ("  Multiple   Spaces  ", "multiple-spaces"),
        ("Ünïcodé", "unicode"),
        ("", "untitled"),
        ("---", "untitled"),
    ],
)
def test_slugify(raw: str, expected: str) -> None:
    assert keys.slugify(raw) == expected


def test_unique_slug_appends_suffix(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('ship','Ship',?,?)",
        (NOW, NOW),
    )
    assert keys.unique_slug(conn, "goal", "Ship") == "ship-2"


def _note(conn: sqlite3.Connection, slug: str) -> None:
    conn.execute(
        "INSERT INTO note (slug,title,created_at,updated_at) VALUES (?,?,?,?)",
        (slug, slug, NOW, NOW),
    )


def test_unique_slug_caps_a_long_title_at_a_word_boundary(conn: sqlite3.Connection) -> None:
    title = " ".join(["decision"] * 25)  # 200 characters

    first = keys.unique_slug(conn, "note", title)
    _note(conn, first)
    second = keys.unique_slug(conn, "note", title)

    assert first == "-".join(["decision"] * 9)  # 80 characters, ending on a whole word
    assert len(first) <= 80 and not first.endswith("-")
    assert second == f"{first}-2"


def test_unique_slug_drops_a_word_the_cap_would_split(conn: sqlite3.Connection) -> None:
    assert keys.unique_slug(conn, "note", "word " * 30) == "-".join(["word"] * 16)


def test_unique_slug_cuts_one_long_word_and_keeps_an_80_character_slug(
    conn: sqlite3.Connection,
) -> None:
    assert keys.unique_slug(conn, "note", "x" * 200) == "x" * 80
    assert keys.unique_slug(conn, "note", "y" * 80) == "y" * 80


def test_project_of() -> None:
    assert keys.project_of("AUTH") == "AUTH"
    assert keys.project_of("AUTH-42") == "AUTH"


def test_next_key_starts_at_one(conn: sqlite3.Connection) -> None:
    assert keys.next_key(conn, "AUTH") == "AUTH-1"


def test_next_key_is_monotonic(conn: sqlite3.Connection) -> None:
    for expected in ("AUTH-1", "AUTH-2", "AUTH-3"):
        key = keys.next_key(conn, "AUTH")
        assert key == expected
        conn.execute(
            "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
            " VALUES (?,'project',?,?,?,?)",
            (key, key, key, NOW, NOW),
        )


def test_retired_keys_are_never_reissued(conn: sqlite3.Connection) -> None:
    for key in ("AUTH-1", "AUTH-2", "AUTH-3"):
        conn.execute(
            "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
            " VALUES (?,'project',?,?,?,?)",
            (key, key, key, NOW, NOW),
        )
    conn.execute("DELETE FROM item WHERE key = 'AUTH-3'")
    # The event log still remembers AUTH-3, so the next key must be AUTH-4.
    conn.execute(
        "INSERT INTO event (ts,item_key,field,new,actor) VALUES (?, 'AUTH-3','created','task','human')",
        (NOW,),
    )
    assert keys.next_key(conn, "AUTH") == "AUTH-4"


def test_next_key_is_scoped_per_project(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
        " VALUES ('AUTH-7','project','AUTH-7','x',?,?)",
        (NOW, NOW),
    )
    assert keys.next_key(conn, "BILL") == "BILL-1"


def test_compute_path_for_root(conn: sqlite3.Connection) -> None:
    assert keys.compute_path(conn, None, "AUTH") == "AUTH"


def test_compute_path_appends_to_parent(conn: sqlite3.Connection) -> None:
    cur = conn.execute(
        "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
        " VALUES ('AUTH','project','AUTH','A',?,?)",
        (NOW, NOW),
    )
    assert keys.compute_path(conn, int(cur.lastrowid), "AUTH-1") == "AUTH/AUTH-1"
