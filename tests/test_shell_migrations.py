"""Schema 4 adds shell terminals without changing stored agent conversations."""
from contextlib import closing
import sqlite3

import pytest

from onigiri import db, items


def legacy_store(path, *, sessions=True):
    conn = db.connect(path)
    schema = db.SCHEMA_PATH.read_text().replace("('claude','codex','shell')", "('claude','codex')")
    conn.executescript(schema)
    conn.execute('PRAGMA user_version = 3')
    project = items.create_item(conn, kind='project', project_slug='APP', title='Project')
    epic = items.create_item(conn, kind='epic', parent_key=project.key, title='Epic')
    story = items.create_item(conn, kind='story', parent_key=epic.key, title='Story')
    task = items.create_item(conn, kind='task', parent_key=story.key, title='Task')
    if sessions:
        for rowid, provider in [(4, 'claude'), (9, 'codex')]:
            conn.execute('INSERT INTO agent_session (rowid,id,item_key,provider,cwd,native_id,status,task_key,tasks,created_at,updated_at,exit_code,error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         (rowid, provider, story.key, provider, '/checkout', provider + '-conversation', 'stopped', task.key, '["APP-3"]', '2026-01-01', '2026-02-01', 7, 'saved failure'))
    else:
        conn.execute('DROP TABLE agent_session')
    conn.commit()
    return conn


def snapshot(conn):
    return {table: [tuple(row) for row in conn.execute(f'SELECT rowid,* FROM {table} ORDER BY rowid')]
            for table in ('item', 'event', 'agent_session')}


def test_v3_upgrade_keeps_agent_rows_and_backup_then_allows_shell(tmp_path):
    path = tmp_path / 'legacy.db'
    with closing(legacy_store(path)) as conn:
        before = snapshot(conn)
        with pytest.raises(sqlite3.IntegrityError, match='CHECK'):
            conn.execute("UPDATE agent_session SET provider='shell' WHERE id='claude'")
        conn.rollback()
        db.init_schema(conn)
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 4
        assert snapshot(conn) == before
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
        assert 'agent_session_scope' in {row['name'] for row in conn.execute('PRAGMA index_list(agent_session)')}
        conn.execute("INSERT INTO agent_session (id,item_key,provider,cwd,status,created_at,updated_at) VALUES ('shell','APP-2','shell','/checkout','exited','2026-03-01','2026-03-01')")
        conn.commit()
        db.init_schema(conn)
        assert conn.execute('SELECT count(*) FROM agent_session').fetchone()[0] == 3
        assert len(list(tmp_path.glob('legacy.db.pre-migration-v3-*.bak'))) == 1
        conn.execute("DELETE FROM item WHERE key='APP-3'")
        assert conn.execute("SELECT task_key FROM agent_session WHERE id='claude'").fetchone()[0] is None
        conn.execute("DELETE FROM item WHERE key='APP-2'")
        assert conn.execute('SELECT count(*) FROM agent_session').fetchone()[0] == 0
    backup, = tmp_path.glob('legacy.db.pre-migration-v3-*.bak')
    with closing(db.connect(backup, read_only=True)) as restored:
        assert restored.execute('PRAGMA user_version').fetchone()[0] == 3
        assert snapshot(restored) == before


def test_pre_sessions_v3_store_gains_shell_registry(tmp_path):
    with closing(legacy_store(tmp_path / 'old.db', sessions=False)) as conn:
        db.init_schema(conn)
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 4
        conn.execute("INSERT INTO agent_session (id,item_key,provider,cwd,status,created_at,updated_at) VALUES ('shell','APP','shell','/checkout','exited','now','now')")
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []


def test_failed_shell_upgrade_restores_original_constraint_and_rows(tmp_path, monkeypatch):
    with closing(legacy_store(tmp_path / 'legacy.db')) as conn:
        before = snapshot(conn)
        original = db.SCHEMA_PATH
        broken = tmp_path / 'broken.sql'
        broken.write_text(original.read_text() + '\nBROKEN SQL;\n')
        monkeypatch.setattr(db, 'SCHEMA_PATH', broken)
        with pytest.raises(sqlite3.OperationalError):
            db.init_schema(conn)
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 3
        assert snapshot(conn) == before
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='agent_session_v3'").fetchone() is None
        with pytest.raises(sqlite3.IntegrityError, match='CHECK'):
            conn.execute("UPDATE agent_session SET provider='shell' WHERE id='claude'")
        conn.rollback()
        monkeypatch.setattr(db, 'SCHEMA_PATH', original)
        db.init_schema(conn)
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 4
        assert snapshot(conn) == before
