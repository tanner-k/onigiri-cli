import sqlite3

import pytest

from onigiri import docs, items, links

NOW = "2026-08-03T12:00:00"


def _fixture(conn: sqlite3.Connection) -> tuple[str, str, str]:
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
    g = docs.create_goal(conn, title="Ship v1", at=NOW).slug
    n = docs.create_note(conn, title="Design", at=NOW).slug
    return p, g, n


def test_resolve_finds_each_type(conn: sqlite3.Connection) -> None:
    p, g, n = _fixture(conn)
    assert links.resolve(conn, p)[0] == "item"
    assert links.resolve(conn, g)[0] == "goal"
    assert links.resolve(conn, n)[0] == "note"


def test_resolve_raises_on_unknown(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        links.resolve(conn, "nothing-here")


def test_create_link(conn: sqlite3.Connection) -> None:
    p, g, _ = _fixture(conn)
    link = links.create_link(conn, p, "advances", g, at=NOW)
    assert (link.src_type, link.dst_type, link.predicate) == ("item", "goal", "advances")


def test_create_link_rejects_unknown_predicate(conn: sqlite3.Connection) -> None:
    p, g, _ = _fixture(conn)
    with pytest.raises(ValueError, match="predicate"):
        links.create_link(conn, p, "refs", g, at=NOW)


def test_create_link_is_idempotent(conn: sqlite3.Connection) -> None:
    p, g, _ = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, p, "advances", g, at=NOW)
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == 1


def test_links_for_returns_both_directions(conn: sqlite3.Connection) -> None:
    p, g, n = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, n, "documents", p, at=NOW)
    assert len(links.links_for(conn, p)) == 2


def test_links_for_filters_by_predicate(conn: sqlite3.Connection) -> None:
    p, g, n = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, n, "documents", p, at=NOW)
    got = links.links_for(conn, p, predicate="advances")
    assert [x.predicate for x in got] == ["advances"]


@pytest.mark.parametrize("victim", ["item", "goal", "note"])
def test_deleting_any_endpoint_garbage_collects(
    conn: sqlite3.Connection, victim: str
) -> None:
    p, g, n = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, n, "documents", p, at=NOW)
    table, ident_col, ident = {
        "item": ("item", "key", p),
        "goal": ("goal", "slug", g),
        "note": ("note", "slug", n),
    }[victim]
    conn.execute(f"DELETE FROM {table} WHERE {ident_col} = ?", (ident,))
    conn.commit()
    remaining = conn.execute("SELECT count(*) FROM link").fetchone()[0]
    assert remaining == (0 if victim == "item" else 1)
