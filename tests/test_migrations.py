import sqlite3
from contextlib import contextmanager

import pytest

from onigiri import db, keys

NOW = "2026-08-03T12:00:00"


def _downgrade_to_v0(conn: sqlite3.Connection) -> None:
    """Turn an empty current schema into the legacy schema used by migration tests."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        for column in ("last_check", "claim_expires_at", "claim_token", "claim_session", "claim_owner", "revision"):
            conn.execute(f"ALTER TABLE item DROP COLUMN {column}")
        conn.execute("DROP TRIGGER item_hierarchy_ins")
        conn.execute("DROP TRIGGER item_hierarchy_upd")
        for suffix, action in (("ins", "INSERT"), ("upd", "UPDATE OF parent_id, kind")):
            conn.execute(
                f"""CREATE TRIGGER item_hierarchy_{suffix} BEFORE {action} ON item
                BEGIN
                  SELECT RAISE(ABORT, 'invalid parent for kind')
                  WHERE NOT COALESCE((
                       (NEW.kind = 'project' AND NEW.parent_id IS NULL)
                    OR (NEW.kind = 'task' AND NEW.parent_id IS NULL)
                    OR (NEW.kind = 'epic' AND
                        (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
                    OR (NEW.kind = 'story' AND
                        (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
                    OR (NEW.kind = 'task' AND
                        (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
                  ), 0);
                END"""
            )
        conn.execute("ALTER TABLE note ADD COLUMN triaged_at TEXT")
        conn.execute("ALTER TABLE goal ADD COLUMN triaged_at TEXT")
        conn.execute("ALTER TABLE goal DROP COLUMN accountability")
        conn.execute("ALTER TABLE goal DROP COLUMN checkin_cadence")
        conn.execute("DROP INDEX event_ts")
        conn.execute("DROP INDEX event_item")
        conn.execute("DROP INDEX event_note")
        conn.execute("DROP INDEX event_goal")
        conn.execute("ALTER TABLE event RENAME TO event_v1")
        conn.execute(
            """CREATE TABLE event (
              id        INTEGER PRIMARY KEY,
              ts        TEXT NOT NULL,
              item_key  TEXT,
              note_slug TEXT,
              field     TEXT NOT NULL,
              old       TEXT,
              new       TEXT,
              actor     TEXT NOT NULL
            ) STRICT"""
        )
        conn.execute(
            """INSERT INTO event (id, ts, item_key, note_slug, field, old, new, actor)
            SELECT id, ts, item_key, note_slug, field, old, new, actor FROM event_v1"""
        )
        conn.execute("DROP TABLE event_v1")
        conn.execute("CREATE INDEX event_ts ON event(ts)")
        conn.execute("CREATE INDEX event_item ON event(item_key, ts)")
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_backup_preserves_v0_event_rows_without_migrating_the_source(tmp_path) -> None:
    source = tmp_path / "v0.db"
    destination = tmp_path / "v0-copy.db"
    conn = db.connect(source)
    try:
        db.init_schema(conn)
        _downgrade_to_v0(conn)
        conn.execute(
            "INSERT INTO event (ts,note_slug,field,new,actor) VALUES (?, 'legacy', 'created', 'note', 'human')",
            (NOW,),
        )
        conn.commit()
    finally:
        conn.close()

    result = db.backup(source, destination)

    assert result["events"] == 1
    for path in (source, destination):
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
            assert "goal_slug" not in {row[1] for row in conn.execute("PRAGMA table_info(event)")}
            assert [tuple(row) for row in conn.execute("SELECT * FROM event ORDER BY id")] == [
                (1, NOW, None, "legacy", "created", None, "note", "human")
            ]
        finally:
            conn.close()


def test_fresh_schema_failure_rolls_back_and_can_restart(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = db.connect(tmp_path / "fresh.db")
    current_schema = db.SCHEMA_PATH
    broken_schema = tmp_path / "broken.sql"
    broken_schema.write_text(
        "CREATE TABLE partial (id INTEGER PRIMARY KEY) STRICT;\nBROKEN SQL;",
        encoding="utf-8",
    )
    monkeypatch.setattr(db, "SCHEMA_PATH", broken_schema)

    with pytest.raises(sqlite3.OperationalError):
        db.init_schema(conn)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    assert conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'partial'"
    ).fetchone() is None

    monkeypatch.setattr(db, "SCHEMA_PATH", current_schema)
    db.init_schema(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()


def test_migrates_v0_schema_data_and_parentless_tasks_once(
    conn: sqlite3.Connection,
) -> None:
    _downgrade_to_v0(conn)
    repo_id = conn.execute(
        "INSERT INTO repo (identity,path,added_at) VALUES ('repo','/repo',?)", (NOW,)
    ).lastrowid
    project_id = conn.execute(
        """INSERT INTO item
        (key,kind,parent_id,path,repo_id,title,created_at,updated_at)
        VALUES ('INBOX','project',NULL,'INBOX',?,'Inbox',?,?)""",
        (repo_id, NOW, NOW),
    ).lastrowid
    conn.execute(
        """INSERT INTO item (key,kind,parent_id,path,title,created_at,updated_at)
        VALUES ('INBOX-1','task',NULL,'INBOX-1','Loose task',?,?)""",
        (NOW, NOW),
    )
    note_id = conn.execute(
        """INSERT INTO note
        (slug,title,kind,triaged_at,created_at,updated_at)
        VALUES ('design','Design','idea',?, ?, ?)""",
        (NOW, NOW, NOW),
    ).lastrowid
    goal_id = conn.execute(
        """INSERT INTO goal
        (slug,title,status,triaged_at,created_at,updated_at)
        VALUES ('ship','Ship','active',?, ?, ?)""",
        (NOW, NOW, NOW),
    ).lastrowid
    conn.execute(
        """INSERT INTO link
        (src_type,src_id,dst_type,dst_id,predicate,created_at)
        VALUES ('note',?,'goal',?,'advances',?)""",
        (note_id, goal_id, NOW),
    )
    label_id = conn.execute(
        "INSERT INTO label (name,color) VALUES ('important','#f00')"
    ).lastrowid
    conn.execute(
        "INSERT INTO item_label (item_id,label_id) VALUES (?,?)",
        (project_id, label_id),
    )
    conn.commit()

    db.init_schema(conn)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert conn.execute("SELECT 1 FROM item WHERE key = 'INBOX-1'").fetchone() is None
    deleted = conn.execute(
        "SELECT field,new,actor FROM event WHERE item_key = 'INBOX-1'"
    ).fetchall()
    assert [tuple(row) for row in deleted] == [
        ("deleted", "parentless task removed", "agent:onigiri-migration")
    ]
    assert keys.next_key(conn, "INBOX") == "INBOX-2"
    assert conn.execute("SELECT count(*) FROM repo").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM item WHERE kind = 'project'").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM note").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM goal").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM item_label").fetchone()[0] == 1
    assert "triaged_at" not in _columns(conn, "note")
    assert "triaged_at" not in _columns(conn, "goal")
    assert {"accountability", "checkin_cadence"} <= _columns(conn, "goal")
    assert "goal_slug" in _columns(conn, "event")

    db.init_schema(conn)

    assert conn.execute(
        "SELECT count(*) FROM event WHERE item_key = 'INBOX-1' AND field = 'deleted'"
    ).fetchone()[0] == 1


def test_migration_removes_only_links_attached_to_retired_tasks(
    conn: sqlite3.Connection,
) -> None:
    _downgrade_to_v0(conn)
    project_id = conn.execute(
        """INSERT INTO item (key,kind,path,title,created_at,updated_at)
        VALUES ('INBOX','project','INBOX','Inbox',?,?)""",
        (NOW, NOW),
    ).lastrowid
    task_id = conn.execute(
        """INSERT INTO item (key,kind,path,title,created_at,updated_at)
        VALUES ('INBOX-1','task','INBOX-1','Loose task',?,?)""",
        (NOW, NOW),
    ).lastrowid
    goal_id = conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('ship','Ship',?,?)",
        (NOW, NOW),
    ).lastrowid
    conn.executemany(
        """INSERT INTO link
        (src_type,src_id,dst_type,dst_id,predicate,created_at)
        VALUES ('item',?,'goal',?,?,?)""",
        [
            (task_id, goal_id, "advances", NOW),
            (project_id, goal_id, "relates_to", NOW),
        ],
    )
    conn.commit()

    db.init_schema(conn)

    links = conn.execute(
        "SELECT src_type,src_id,dst_type,dst_id,predicate FROM link"
    ).fetchall()
    assert [tuple(link) for link in links] == [
        ("item", project_id, "goal", goal_id, "relates_to")
    ]


def test_migrates_legacy_goal_event_addresses(conn: sqlite3.Connection) -> None:
    _downgrade_to_v0(conn)
    conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('goal-only','Goal',?,?)",
        (NOW, NOW),
    )
    conn.execute(
        "INSERT INTO note (slug,title,created_at,updated_at) VALUES ('shared','Note',?,?)",
        (NOW, NOW),
    )
    conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('shared','Goal',?,?)",
        (NOW, NOW),
    )
    events = [
        ("goal-only", "title", "Renamed"),
        ("shared", "created", "goal"),
        ("shared", "measure", "deploys"),
        ("shared", "target", "10"),
        ("shared", "status", "met"),
        ("shared", "title", "Title"),
        ("shared", "body", "Body"),
    ]
    conn.executemany(
        """INSERT INTO event (ts,note_slug,field,new,actor)
        VALUES (?, ?, ?, ?, 'human')""",
        [(NOW, slug, field, new) for slug, field, new in events],
    )
    conn.commit()

    db.init_schema(conn)

    got = {
        row["field"]: (row["note_slug"], row["goal_slug"])
        for row in conn.execute(
            "SELECT note_slug,goal_slug,field FROM event ORDER BY id"
        )
        if row["note_slug"] == "goal-only" or row["goal_slug"] == "goal-only"
    }
    assert got == {"title": (None, "goal-only")}
    shared = {
        row["field"]: (row["note_slug"], row["goal_slug"])
        for row in conn.execute(
            "SELECT note_slug,goal_slug,field FROM event WHERE note_slug = 'shared' OR goal_slug = 'shared'"
        )
    }
    assert shared == {
        "created": (None, "shared"),
        "measure": (None, "shared"),
        "target": (None, "shared"),
        "status": (None, "shared"),
        "title": ("shared", None),
        "body": ("shared", None),
    }


def test_migration_rolls_back_on_malformed_legacy_event(
    conn: sqlite3.Connection,
) -> None:
    _downgrade_to_v0(conn)
    conn.execute(
        """INSERT INTO item (key,kind,path,title,created_at,updated_at)
        VALUES ('INBOX-1','task','INBOX-1','Loose task',?,?)""",
        (NOW, NOW),
    )
    conn.execute(
        "INSERT INTO note (slug,title,triaged_at,created_at,updated_at) VALUES ('bad','Bad',?,?,?)",
        (NOW, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO event
        (ts,item_key,note_slug,field,new,actor)
        VALUES (?,'INBOX-1','bad','created','task','human')""",
        (NOW,),
    )
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        db.init_schema(conn)

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    assert conn.execute("SELECT 1 FROM item WHERE key = 'INBOX-1'").fetchone()
    assert "triaged_at" in _columns(conn, "note")
    assert "triaged_at" in _columns(conn, "goal")


def test_migrates_v1_items_to_claim_and_revision_columns(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO item (key,kind,path,title,created_at,updated_at) VALUES ('AUTH','project','AUTH','Auth',?,?)",
        (NOW, NOW),
    )
    conn.commit()
    for column in ("last_check", "claim_expires_at", "claim_token", "claim_session", "claim_owner", "revision"):
        conn.execute(f"ALTER TABLE item DROP COLUMN {column}")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()

    db.init_schema(conn)

    row = conn.execute(
        "SELECT revision,claim_owner,claim_session,claim_token,claim_expires_at FROM item WHERE key = 'AUTH'"
    ).fetchone()
    assert tuple(row) == (1, None, None, None, None)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    db.init_schema(conn)
    assert conn.execute("SELECT count(*) FROM item WHERE key = 'AUTH'").fetchone()[0] == 1


def test_migrates_v2_items_to_nullable_check_evidence(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO item (key,kind,path,title,created_at,updated_at) VALUES ('AUTH','project','AUTH','Auth',?,?)",
        (NOW, NOW),
    )
    conn.commit()
    conn.execute("ALTER TABLE item DROP COLUMN last_check")
    conn.execute("PRAGMA user_version = 2")
    conn.commit()

    db.init_schema(conn)

    row = conn.execute("SELECT last_check FROM item WHERE key = 'AUTH'").fetchone()
    assert row["last_check"] is None
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


def test_v2_store_gets_current_tables_on_first_open(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE memory")
    conn.execute("DROP TABLE recall_log")
    conn.execute("ALTER TABLE item DROP COLUMN last_check")
    conn.execute("PRAGMA user_version = 2")
    conn.commit()

    db.init_schema(conn)

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"memory", "recall_log"} <= tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


def _make_old_store(path, version: int) -> None:
    """Build a store at schema 1 or 2 by stripping newer columns off the current one."""
    conn = db.connect(path)
    try:
        db.init_schema(conn)
        conn.execute("ALTER TABLE item DROP COLUMN last_check")
        if version == 1:
            for column in ("claim_expires_at", "claim_token", "claim_session", "claim_owner", "revision"):
                conn.execute(f"ALTER TABLE item DROP COLUMN {column}")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.execute(
            "INSERT INTO item (key,kind,parent_id,path,title,created_at,updated_at)"
            " VALUES ('KEEP','project',NULL,'KEEP','Keep me',?,?)", (NOW, NOW)
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("version", [1, 2])
def test_old_store_migration_keeps_validated_pre_migration_backup(tmp_path, version: int) -> None:
    path = tmp_path / "old.db"
    _make_old_store(path, version)

    conn = db.connect(path)
    try:
        db.init_schema(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()

    backups = list(tmp_path.glob("old.db.pre-migration-*.bak"))
    assert len(backups) == 1
    restored = db.connect(backups[0], read_only=True)
    try:
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("PRAGMA user_version").fetchone()[0] == version
        assert restored.execute("SELECT title FROM item WHERE key = 'KEEP'").fetchone()[0] == "Keep me"
    finally:
        restored.close()


def test_v0_migration_keeps_legacy_event_in_pre_migration_backup(tmp_path) -> None:
    path = tmp_path / "old.db"
    conn = db.connect(path)
    try:
        db.init_schema(conn)
        _downgrade_to_v0(conn)
        conn.execute(
            "INSERT INTO event (ts,note_slug,field,new,actor)"
            " VALUES (?, 'legacy', 'created', 'note', 'human')",
            (NOW,),
        )
        conn.commit()
        db.init_schema(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()

    backups = list(tmp_path.glob("old.db.pre-migration-v0-*.bak"))
    assert len(backups) == 1
    restored = db.connect(backups[0], read_only=True)
    try:
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 0
        assert "goal_slug" not in _columns(restored, "event")
        assert restored.execute("SELECT note_slug FROM event").fetchone()[0] == "legacy"
    finally:
        restored.close()


def test_failed_backup_aborts_migration_without_changing_store(tmp_path, monkeypatch) -> None:
    path = tmp_path / "old.db"
    _make_old_store(path, 1)

    def fail_backup(source, destination):
        destination.write_bytes(b"incomplete")
        raise ValueError("backup validation failed")

    monkeypatch.setattr(db, "backup", fail_backup)
    conn = db.connect(path)
    try:
        with pytest.raises(ValueError, match="backup validation failed"):
            db.init_schema(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("SELECT title FROM item WHERE key = 'KEEP'").fetchone()[0] == "Keep me"
        assert "revision" not in _columns(conn, "item")
    finally:
        conn.close()
    assert list(tmp_path.glob("*.bak")) == []


def _assert_other_writer_blocked(path) -> None:
    writer = sqlite3.connect(path, timeout=0)
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            writer.execute("UPDATE item SET title = 'raced' WHERE key = 'KEEP'")
    finally:
        writer.close()


def test_source_write_lock_is_held_during_backup(tmp_path, monkeypatch) -> None:
    path = tmp_path / "old.db"
    _make_old_store(path, 1)
    real_backup = db.backup

    def inspect_backup(source, destination):
        _assert_other_writer_blocked(source)
        return real_backup(source, destination)

    monkeypatch.setattr(db, "backup", inspect_backup)
    conn = db.connect(path)
    try:
        db.init_schema(conn)
    finally:
        conn.close()


def test_source_write_lock_is_held_between_migration_steps(tmp_path, monkeypatch) -> None:
    path = tmp_path / "old.db"
    _make_old_store(path, 1)
    real_step = db._migrate_v2_to_v3

    def inspect_step(conn, *args, **kwargs):
        _assert_other_writer_blocked(path)
        return real_step(conn, *args, **kwargs)

    monkeypatch.setattr(db, "_migrate_v2_to_v3", inspect_step)
    conn = db.connect(path)
    try:
        db.init_schema(conn)
    finally:
        conn.close()


def test_later_migration_failure_rolls_back_all_schema_steps(tmp_path, monkeypatch) -> None:
    path = tmp_path / "old.db"
    _make_old_store(path, 1)

    def fail_last_step(conn, *args, **kwargs):
        raise RuntimeError("last step failed")

    monkeypatch.setattr(db, "_migrate_v2_to_v3", fail_last_step)
    conn = db.connect(path)
    try:
        with pytest.raises(RuntimeError, match="last step failed"):
            db.init_schema(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert "revision" not in _columns(conn, "item")
        assert conn.execute("SELECT title FROM item WHERE key = 'KEEP'").fetchone()[0] == "Keep me"
    finally:
        conn.close()


def test_current_fresh_and_in_memory_initialization_create_no_backup(tmp_path) -> None:
    current_path = tmp_path / "current.db"
    fresh_path = tmp_path / "fresh.db"
    current = db.connect(current_path)
    fresh = db.connect(fresh_path)
    memory = db.connect(":memory:")
    try:
        db.init_schema(current)
        db.init_schema(current)
        db.init_schema(fresh)
        db.init_schema(memory)
        assert current.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert fresh.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert memory.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        memory.execute("ALTER TABLE item DROP COLUMN last_check")
        memory.execute("PRAGMA user_version = 2")
        memory.commit()
        db.init_schema(memory)
        assert memory.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        current.close()
        fresh.close()
        memory.close()
    assert list(tmp_path.glob("*.bak")) == []


@pytest.mark.parametrize("version", [1, 2])
def test_concurrent_initializers_converge_on_an_old_store(tmp_path, version: int) -> None:
    import threading

    path = tmp_path / "old.db"
    _make_old_store(path, version)
    workers = 6
    barrier = threading.Barrier(workers)
    errors: list[BaseException] = []

    def opener() -> None:
        conn = db.connect(path)
        try:
            barrier.wait()
            db.init_schema(conn)
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=opener) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert {"revision", "claim_token", "last_check"} <= _columns(conn, "item")
        assert conn.execute("SELECT title FROM item WHERE key = 'KEEP'").fetchone()[0] == "Keep me"
    finally:
        conn.close()
    assert len(list(tmp_path.glob("old.db.pre-migration-*.bak"))) == 1


@pytest.mark.parametrize("version", [1, 2])
def test_opener_that_loses_the_lock_race_rechecks_instead_of_remigrating(
    tmp_path, monkeypatch: pytest.MonkeyPatch, version: int
) -> None:
    path = tmp_path / "old.db"
    _make_old_store(path, version)
    real_lock = db._migration_lock
    interleaved: list[bool] = []

    @contextmanager
    def lose_the_race(lock_path):
        # Another opener finishes the upgrade after this one reads the version
        # but before it acquires the backup/migration lock.
        if not interleaved:
            interleaved.append(True)
            other = db.connect(path)
            try:
                db.init_schema(other)
            finally:
                other.close()
        with real_lock(lock_path):
            yield

    monkeypatch.setattr(db, "_migration_lock", lose_the_race)
    conn = db.connect(path)
    try:
        db.init_schema(conn)
        assert interleaved == [True]
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()
    assert len(list(tmp_path.glob("old.db.pre-migration-*.bak"))) == 1
