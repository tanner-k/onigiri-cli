import json
import sqlite3
import threading

import pytest

from onigiri import db

NOW = "2026-08-03T12:00:00"


def _mk(conn: sqlite3.Connection, key: str, kind: str, parent_id: int | None) -> int:
    cur = conn.execute(
        "INSERT INTO item (key, kind, parent_id, path, title, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (key, kind, parent_id, key, key, NOW, NOW),
    )
    return int(cur.lastrowid)


def test_foreign_keys_are_on(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_journal_mode_is_wal(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_init_schema_is_idempotent(conn: sqlite3.Connection) -> None:
    db.init_schema(conn)  # must not raise


def test_strict_rejects_wrong_type(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO item (key, kind, path, title, priority, created_at, updated_at)"
            " VALUES ('A','project','A','A','not-an-int',?,?)",
            (NOW, NOW),
        )


@pytest.mark.parametrize(
    ("kind", "parent_kind"),
    [("epic", None), ("story", "project"), ("task", "epic"), ("epic", "story")],
)
def test_hierarchy_trigger_rejects_bad_parent(
    conn: sqlite3.Connection, kind: str, parent_kind: str | None
) -> None:
    parent_id = None
    if parent_kind is not None:
        chain = ["project", "epic", "story"]
        pid = None
        for i, k in enumerate(chain[: chain.index(parent_kind) + 1]):
            pid = _mk(conn, f"P{i}", k, pid)
        parent_id = pid
    with pytest.raises(sqlite3.IntegrityError):
        _mk(conn, "X", kind, parent_id)


def test_hierarchy_trigger_accepts_valid_chain(conn: sqlite3.Connection) -> None:
    p = _mk(conn, "AUTH", "project", None)
    e = _mk(conn, "AUTH-1", "epic", p)
    s = _mk(conn, "AUTH-2", "story", e)
    _mk(conn, "AUTH-3", "task", s)


def test_hierarchy_trigger_rejects_parentless_task(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _mk(conn, "AUTH-9", "task", None)


def test_cascade_delete_removes_descendants(conn: sqlite3.Connection) -> None:
    p = _mk(conn, "AUTH", "project", None)
    e = _mk(conn, "AUTH-1", "epic", p)
    s = _mk(conn, "AUTH-2", "story", e)
    _mk(conn, "AUTH-3", "task", s)
    conn.execute("DELETE FROM item WHERE id = ?", (p,))
    assert conn.execute("SELECT count(*) FROM item").fetchone()[0] == 0


def test_link_rejects_unknown_predicate(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO link (src_type,src_id,dst_type,dst_id,predicate,created_at)"
            " VALUES ('item',1,'goal',1,'refs',?)",
            (NOW,),
        )


def test_deleting_item_garbage_collects_links(conn: sqlite3.Connection) -> None:
    a = _mk(conn, "AUTH", "project", None)
    conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('ship','Ship',?,?)",
        (NOW, NOW),
    )
    gid = conn.execute("SELECT id FROM goal").fetchone()[0]
    conn.execute(
        "INSERT INTO link (src_type,src_id,dst_type,dst_id,predicate,created_at)"
        " VALUES ('item',?,'goal',?,'advances',?)",
        (a, gid, NOW),
    )
    conn.execute("DELETE FROM item WHERE id = ?", (a,))
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == 0


def test_read_only_connection_rejects_writes(tmp_path) -> None:
    path = tmp_path / "ro.db"
    c = db.connect(path)
    db.init_schema(c)
    c.close()
    ro = db.connect(path, read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute(
            "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('x','x',?,?)",
            (NOW, NOW),
        )
    ro.close()


@pytest.mark.parametrize("literal", ["#2026", "?draft", "%25"])
def test_backup_uses_literal_special_character_source_and_destination_paths(tmp_path, literal) -> None:
    source = tmp_path / f"source{literal}.db"
    destination = tmp_path / f"backup{literal}.db"
    sibling = tmp_path / "source.db"
    _source_with_authoritative_rows(source)
    _source_with_authoritative_rows(sibling)
    for path, value in ((source, "requested"), (sibling, "sibling")):
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE marker (value TEXT NOT NULL)")
            conn.execute("INSERT INTO marker VALUES (?)", (value,))
            conn.commit()
        finally:
            conn.close()

    db.backup(source, destination)

    restored = sqlite3.connect(destination)
    try:
        assert restored.execute("SELECT value FROM marker").fetchone()[0] == "requested"
    finally:
        restored.close()
    assert destination.exists()


def _backup_snapshot(path) -> dict[str, object]:
    conn = sqlite3.connect(path)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(item)")}
        return {
            "keys": [row[0] for row in conn.execute("SELECT key FROM item ORDER BY key")],
            "links": [tuple(row) for row in conn.execute(
                "SELECT src_type,src_id,dst_type,dst_id,predicate FROM link ORDER BY id"
            )],
            "evidence": [tuple(row) for row in conn.execute(
                "SELECT key,last_check FROM item ORDER BY key"
            )] if "last_check" in columns else [],
            "events": [tuple(row) for row in conn.execute(
                "SELECT id,ts,item_key,note_slug,goal_slug,field,old,new,actor FROM event ORDER BY id"
            )],
        }
    finally:
        conn.close()


def _source_with_authoritative_rows(path) -> None:
    conn = db.connect(path)
    try:
        db.init_schema(conn)
        project = _mk(conn, "AUTH", "project", None)
        epic = _mk(conn, "AUTH-1", "epic", project)
        story = _mk(conn, "AUTH-2", "story", epic)
        task = _mk(conn, "AUTH-3", "task", story)
        conn.execute("UPDATE item SET last_check = ? WHERE id = ?", (
            json.dumps({"outcome": "passed", "source": "local"}), task,
        ))
        conn.execute(
            "INSERT INTO note (slug,title,created_at,updated_at) VALUES ('evidence','Evidence',?,?)",
            (NOW, NOW),
        )
        note = conn.execute("SELECT id FROM note WHERE slug = 'evidence'").fetchone()[0]
        conn.execute(
            "INSERT INTO link (src_type,src_id,dst_type,dst_id,predicate,created_at) "
            "VALUES ('note',?,'item',?,'documents',?)",
            (note, task, NOW),
        )
        conn.execute(
            "INSERT INTO event (ts,item_key,field,new,actor) VALUES (?,'AUTH-3','check_result',?,'agent:test')",
            (NOW, '{"outcome":"passed"}'),
        )
        conn.commit()
    finally:
        conn.close()


def test_backup_creates_a_validated_snapshot_without_touching_its_source(tmp_path) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "backup.db"
    _source_with_authoritative_rows(source)
    before = _backup_snapshot(source)

    result = db.backup(source, destination)

    assert result == {
        "source": str(source),
        "destination": str(destination),
        "keys": 4,
        "links": 1,
        "evidence": 1,
        "events": 1,
    }
    assert _backup_snapshot(source) == before == _backup_snapshot(destination)
    restored = sqlite3.connect(destination)
    try:
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        restored.close()


def test_backup_refuses_an_existing_destination(tmp_path) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "backup.db"
    _source_with_authoritative_rows(source)
    destination.write_bytes(b"keep me")

    with pytest.raises(ValueError, match="destination already exists"):
        db.backup(source, destination)

    assert destination.read_bytes() == b"keep me"


def test_backup_refuses_a_dangling_symlink_destination(tmp_path) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "backup.db"
    target = tmp_path / "missing.db"
    _source_with_authoritative_rows(source)
    destination.symlink_to(target)

    with pytest.raises(ValueError, match="destination already exists"):
        db.backup(source, destination)

    assert destination.is_symlink()
    assert destination.readlink() == target


def test_backup_copies_a_committed_snapshot_while_a_writer_is_active(tmp_path) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "backup.db"
    _source_with_authoritative_rows(source)
    started = threading.Event()
    release = threading.Event()

    def writer() -> None:
        conn = db.connect(source)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE item SET title = 'Updated' WHERE key = 'AUTH-3'")
            started.set()
            release.wait()
            conn.commit()
        finally:
            conn.close()

    thread = threading.Thread(target=writer)
    thread.start()
    assert started.wait(timeout=5)
    outcome: list[Exception] = []
    copying = threading.Thread(target=lambda: _capture_backup(source, destination, outcome))
    copying.start()
    copying.join(timeout=5)
    release.set()
    thread.join(timeout=5)
    assert not copying.is_alive()
    assert not thread.is_alive()
    assert outcome == []

    restored = sqlite3.connect(destination)
    try:
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("SELECT title FROM item WHERE key = 'AUTH-3'").fetchone()[0] == "AUTH-3"
    finally:
        restored.close()


def _capture_backup(source, destination, outcome: list[Exception]) -> None:
    try:
        db.backup(source, destination)
    except Exception as exc:
        outcome.append(exc)


def test_existing_store_gains_recall_log_table(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE recall_log")
    conn.commit()
    db.init_schema(conn)
    assert conn.execute("SELECT count(*) FROM recall_log").fetchone()[0] == 0
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
