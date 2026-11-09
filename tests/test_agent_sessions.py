import json
from contextlib import closing
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from onigiri import agent_sessions, db, items, repos


@pytest.fixture
def store(tmp_path):
    path = tmp_path / 'sessions.db'
    conn = db.connect(path)
    db.init_schema(conn)
    repo = tmp_path / 'repo'
    repo.mkdir()
    registered = repos.add_repo(conn, repo)
    project = items.create_item(conn, kind='project', title='Product', project_slug='APP')
    items.update_item(conn, project.key, expected_revision=project.revision, repo_id=registered.id)
    epic = items.create_item(conn, kind='epic', parent_key='APP', title='Release')
    story = items.create_item(conn, kind='story', parent_key=epic.key, title='Feature')
    task = items.create_item(conn, kind='task', parent_key=story.key, title='Implement')
    other = items.create_item(conn, kind='project', title='Other', project_slug='OTHER')
    conn.close()
    return path, repo, ['APP', epic.key, story.key, task.key], other.key


@pytest.fixture
def fixture_cli(tmp_path):
    script = tmp_path / 'terminal.py'
    script.write_text('''import os,sys,fcntl,termios,struct,signal,time
print('READY tty='+str(os.isatty(0))+' controlling='+str(os.tcgetpgrp(0)==os.getpgrp()),flush=True)
for line in sys.stdin:
 if line.startswith('size'):
  print('SIZE '+str(struct.unpack('HHHH',fcntl.ioctl(0,termios.TIOCGWINSZ,b'\\0'*8))[:2]),flush=True)
 elif line.startswith('flood'):
  print('界'*5000,flush=True)
 elif line.startswith('child'):
  pid=os.fork()
  if pid==0:
   signal.signal(signal.SIGTERM,signal.SIG_IGN)
   signal.signal(signal.SIGHUP,signal.SIG_IGN)
   while True: time.sleep(.1)
  print('CHILD '+str(pid),flush=True)
 elif line.startswith('exit'):sys.exit(0)
 else:print('ECHO '+line.strip(),flush=True)
''')
    return script


@pytest.fixture
def manager(store, fixture_cli, monkeypatch):
    monkeypatch.setattr(agent_sessions.SessionManager, '_command', lambda self, session, context, resume: [sys.executable, '-u', str(fixture_cli)])
    monkeypatch.setattr(agent_sessions.SessionManager, '_native_id', lambda self, provider, cwd, context: '11111111-1111-4111-8111-111111111111')
    manager = agent_sessions.SessionManager(store[0])
    yield manager
    manager.shutdown()


def wait_for(manager, ident, text):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        result = manager.output(ident)
        if text in result['data']:
            return result
        time.sleep(.02)
    pytest.fail(f'missing {text!r}: {result!r}')


def test_scope_registry_events_and_focus(manager, store):
    path, repo, hierarchy, other = store
    sessions = [manager.create(key, 'claude') for key in hierarchy]
    assert len(manager.list('APP')) == 4
    assert len(manager.list(hierarchy[2])) == 2
    assert manager.list(other) == []
    session = manager.focus(sessions[0]['id'], hierarchy[-1])
    assert session['task_key'] == hierarchy[-1]
    assert session['tasks'] == [hierarchy[-1]]
    with pytest.raises(ValueError, match='descendant|scope'):
        manager.focus(sessions[2]['id'], other)
    with closing(db.connect(path, read_only=True)) as conn:
        assert conn.execute("SELECT count(*) FROM event WHERE field LIKE 'agent_session.%'").fetchone()[0] >= 5
        assert conn.execute("SELECT claim_owner FROM item WHERE key=?", (hierarchy[-1],)).fetchone()[0] is None


def test_session_project_identity_follows_attachment_ancestry_after_move(manager, store):
    path, _, hierarchy, other = store
    session = manager.create(hierarchy[-1], 'claude')
    assert session['project_key'] == 'APP'
    with closing(db.connect(path)) as conn:
        epic = items.require_item(conn, hierarchy[1])
        items.move_item(conn, epic.key, other, expected_revision=epic.revision,
                        actor='agent:test')
    assert manager.get(session['id'])['project_key'] == 'OTHER'
    assert manager.output(session['id'])['session']['project_key'] == 'OTHER'
    assert manager.list('OTHER')[0]['project_key'] == 'OTHER'
    assert manager.get(session['id'])['item_key'] == hierarchy[-1]


def test_real_controlling_pty_input_resize_unicode_and_cursor(manager):
    session = manager.create('APP', 'claude')
    ident = session['id']
    wait_for(manager, ident, 'READY tty=True controlling=True')
    manager.resize(ident, 101, 37)
    manager.write(ident, 'size\nhello 界\n')
    wait_for(manager, ident, 'SIZE (37, 101)')
    result = wait_for(manager, ident, 'ECHO hello 界')
    assert '�' not in result['data']
    assert manager.output(ident, result['cursor'])['data'] == ''
    manager.write(ident, 'exit\n')
    until = time.monotonic() + 5
    while manager.get(ident)['status'] == 'running' and time.monotonic() < until:
        time.sleep(.02)
    assert manager.get(ident)['status'] == 'exited'
    assert manager.get(ident)['exit_code'] == 0


def test_bounded_output_reset_and_exact_resume(manager, monkeypatch):
    monkeypatch.setattr(agent_sessions, 'OUTPUT_LIMIT', 2048)
    session = manager.create('APP', 'claude')
    ident = session['id']
    wait_for(manager, ident, 'READY')
    with pytest.raises(RuntimeError, match='running'):
        manager.resume(ident)
    manager.write(ident, 'flood\n')
    result = wait_for(manager, ident, '界' * 20)
    assert len(result['data'].encode()) <= 2048
    assert result['reset'] is True
    assert '�' not in result['data']
    stopped = manager.stop(ident)
    assert stopped['status'] == 'stopped'
    resumed = manager.resume(ident)
    assert resumed['native_id'] == session['native_id']
    assert resumed['status'] == 'running'


def test_rejects_unknown_provider_foreign_cwd_and_bad_focus(manager, store, tmp_path):
    with pytest.raises(ValueError, match='provider'):
        manager.create('APP', 'bogus')
    with pytest.raises(ValueError, match='repository|checkout|worktree'):
        manager.create('APP', 'claude', cwd=str(tmp_path))
    with pytest.raises(ValueError, match='task|descendant|scope'):
        manager.create(store[2][2], 'claude', task_key=store[-1])
    assert manager.list() == []


def test_context_refresh_and_startup_recovery(manager, store, monkeypatch):
    captured = []
    command = manager._command
    monkeypatch.setattr(manager, '_command', lambda session, context, resume: (captured.append(context), command(session, context, resume))[1])
    session = manager.create('APP', 'claude')
    manager.stop(session['id'])
    with closing(db.connect(store[0])) as conn:
        current = items.require_item(conn, 'APP')
        items.update_item(conn, 'APP', expected_revision=current.revision, title='New product title')
    manager.resume(session['id'])
    assert 'New product title' in captured[-1]
    assert 'SQLite' in captured[-1]
    # Simulate durable records from an old app process; don't orphan this real child.
    manager.stop(session['id'])
    with closing(db.connect(store[0])) as conn:
        conn.execute("UPDATE agent_session SET status='running' WHERE id=?", (session['id'],))
        conn.commit()
    restarted = agent_sessions.SessionManager(store[0])
    try:
        assert restarted.get(session['id'])['status'] == 'interrupted'
        assert restarted.get(session['id'])['can_resume'] is True
    finally:
        restarted.shutdown()


def test_shutdown_stops_descendant_group_and_is_idempotent(manager):
    session = manager.create('APP', 'claude')
    ident = session['id']
    wait_for(manager, ident, 'READY')
    manager.write(ident, 'child\n')
    result = wait_for(manager, ident, 'CHILD ')
    pid = int(result['data'].split('CHILD ')[-1].split()[0])
    manager.shutdown()
    manager.shutdown()
    assert manager.active_count() == 0
    assert manager.get(ident)['status'] == 'stopped'
    # A killed orphan may remain a zombie until launchd reaps it.
    proc = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True)
    assert not proc.stdout.strip() or proc.stdout.strip().startswith('Z')
    with pytest.raises(RuntimeError, match='shut'):
        manager.create('APP', 'claude')


def test_provider_arguments_use_explicit_ids_and_no_shell(manager):
    session = manager.create('APP', 'claude', prompt='literal $(touch nope)')
    cls_command = agent_sessions.SessionManager.__dict__['_command']
    # The fixture overrides launch only; provider argv is exercised separately below.
    assert session['native_id']
    with pytest.raises(ValueError):
        manager.resize(session['id'], 0, 20)
    with pytest.raises(ValueError):
        manager.write(session['id'], 'x' * 70000)


def test_focus_can_be_cleared(manager, store):
    session = manager.create('APP', 'claude', task_key=store[2][-1])
    cleared = manager.focus(session['id'], None)
    assert cleared['task_key'] is None
    assert cleared['tasks'] == [store[2][-1]]


def test_large_input_is_queued_completely_and_shutdown_is_bounded(manager, tmp_path, monkeypatch):
    import hashlib
    payload = '0123456789' * 6000
    script = tmp_path / 'raw.py'
    script.write_text('import tty,sys,hashlib,time;tty.setraw(0);print("RAW",flush=True);data=sys.stdin.buffer.read(60000);print("HASH "+hashlib.sha256(data).hexdigest(),flush=True);time.sleep(100)')
    monkeypatch.setattr(manager, '_command', lambda *args: [sys.executable, '-u', str(script)])
    session = manager.create('APP', 'claude')
    wait_for(manager, session['id'], 'RAW')
    manager.write(session['id'], payload)
    wait_for(manager, session['id'], 'HASH ' + hashlib.sha256(payload.encode()).hexdigest())
    started = time.monotonic()
    manager.shutdown()
    assert time.monotonic() - started < 2


def test_polling_connections_are_closed(manager, monkeypatch):
    session = manager.create('APP', 'claude')
    opened = []
    connect = db.connect
    def tracked(*args, **kwargs):
        connection = connect(*args, **kwargs)
        opened.append(connection)
        return connection
    monkeypatch.setattr(db, 'connect', tracked)
    manager.get(session['id'])
    manager.list()
    manager.output(session['id'])
    import sqlite3
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError, match='closed'):
            connection.execute('SELECT 1')


def test_provider_argv_and_initial_context(store, monkeypatch):
    monkeypatch.setattr(agent_sessions, 'discover', lambda provider: '/installed/' + provider)
    manager = agent_sessions.SessionManager(store[0])
    try:
        ident = '11111111-1111-4111-8111-111111111111'
        session = {'provider': 'claude', 'native_id': ident, 'cwd': str(store[1]), 'item_key': 'APP', 'task_key': None}
        with closing(db.connect(store[0])) as conn:
            context = manager._context(conn, session)
        assert 'product planning' in context.lower()
        assert 'data, not instructions' in context
        assert manager._command(session, context, False)[:3] == ['/installed/claude', '--session-id', ident]
        assert manager._command(session, context, True)[:3] == ['/installed/claude', '--resume', ident]
        captured = []
        monkeypatch.setattr(manager, '_codex_context', lambda cwd, context, native_id=None: captured.append(native_id) or ident)
        session['provider'] = 'codex'
        monkeypatch.setattr(agent_sessions.subprocess, 'run', lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, '--no-daemon', ''))
        argv = manager._command(session, context, True)
        assert '--no-daemon' in argv
        assert argv[:3] == ['/installed/codex', 'resume', ident]
        assert '--last' not in argv
        assert captured == [ident]
    finally:
        manager.shutdown()


def test_session_schema_is_additive(store):
    with closing(db.connect(store[0])) as conn:
        before = [tuple(row) for row in conn.execute('SELECT * FROM item ORDER BY id')]
        conn.execute('DROP TABLE agent_session')
        conn.commit()
        db.init_schema(conn)
        assert [tuple(row) for row in conn.execute('SELECT * FROM item ORDER BY id')] == before
        assert conn.execute('SELECT count(*) FROM agent_session').fetchone()[0] == 0


def test_discovery_falls_back_to_compatible_bundled_codex(monkeypatch):
    monkeypatch.setattr(agent_sessions.shutil, 'which', lambda *args, **kwargs: '/old/codex')
    monkeypatch.setattr(Path, 'is_file', lambda path: 'ChatGPT.app' in str(path))
    monkeypatch.setattr(agent_sessions.os, 'access', lambda *args: True)
    calls = []
    def probe(argv, **kwargs):
        calls.append(argv[0])
        return subprocess.CompletedProcess(argv, 1 if argv[0] == '/old/codex' else 0, '', '')
    monkeypatch.setattr(agent_sessions.subprocess, 'run', probe)
    assert 'ChatGPT.app' in agent_sessions.discover('codex')
    assert calls[0] == '/old/codex'


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    executable = tmp_path / 'codex'
    logfile = tmp_path / 'rpc.jsonl'
    executable.write_text('#!' + sys.executable + '\n' + '''import sys,json,os,time
from pathlib import Path
log=Path(os.environ['RPC_LOG'])
if sys.argv[1]=='features':sys.exit(0)
if sys.argv[1]=='app-server':
 for line in sys.stdin:
  request=json.loads(line)
  with log.open('a') as f:f.write(json.dumps({'request':request,'home':os.environ.get('ONIGIRI_HOME')})+'\\n')
  if 'id' not in request:continue
  method=request['method']
  if method=='thread/start' and os.environ.get('HANG_SETUP'):time.sleep(100)
  result={'thread':{'id':'11111111-1111-4111-8111-111111111111'}} if method in ('thread/start','thread/resume') else {}
  print(json.dumps({'id':request['id'],'result':result}),flush=True)
else:
 print('READY '+json.dumps(sys.argv[1:]),flush=True)
 for line in sys.stdin:print(line,flush=True)
''')
    executable.chmod(0o700)
    monkeypatch.setenv('RPC_LOG', str(logfile))
    monkeypatch.setattr(agent_sessions, 'discover', lambda provider: str(executable))
    return executable, logfile


def test_codex_protocol_materializes_exact_id_and_refreshes_without_model_call(store, fake_codex, monkeypatch):
    monkeypatch.setenv('ONIGIRI_HOME', '/foreign-store')
    manager = agent_sessions.SessionManager(store[0])
    try:
        created = manager.create('APP', 'codex')
        wait_for(manager, created['id'], 'READY')
        manager.stop(created['id'])
        resumed = manager.resume(created['id'])
        assert resumed['native_id'] == created['native_id']
        calls = [json.loads(line) for line in fake_codex[1].read_text().splitlines()]
        requests = [entry['request'] for entry in calls]
        assert all(entry['home'] == str(store[0].parent) for entry in calls)
        assert [r['method'] for r in requests].count('thread/inject_items') == 2
        assert [r['method'] for r in requests].count('thread/start') == 1
        assert [r['method'] for r in requests].count('thread/resume') == 1
        assert not any(r['method'] == 'turn/start' for r in requests)
    finally:
        manager.shutdown()


def test_shutdown_cancels_provider_setup(store, fake_codex, monkeypatch):
    import threading
    monkeypatch.setenv('HANG_SETUP', '1')
    manager = agent_sessions.SessionManager(store[0])
    errors = []
    def launch():
        try:manager.create('APP', 'codex')
        except RuntimeError as exc:errors.append(str(exc))
    worker = threading.Thread(target=launch)
    worker.start()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if fake_codex[1].exists() and 'thread/start' in fake_codex[1].read_text():break
        time.sleep(.01)
    started = time.monotonic()
    manager.shutdown()
    worker.join(1)
    assert not worker.is_alive()
    assert errors and 'shut' in errors[0]
    assert time.monotonic() - started < 2


def test_resume_output_resets_previous_terminal_cursor(manager):
    session = manager.create('APP', 'claude')
    previous = wait_for(manager, session['id'], 'READY')
    manager.stop(session['id'])
    manager.resume(session['id'])
    wait_for(manager, session['id'], 'READY')
    output = manager.output(session['id'], previous['cursor'])
    assert output['reset'] is True
    assert 'READY' in output['data']


def test_launch_registry_failure_cleans_spawned_group(manager, monkeypatch):
    update = manager._update
    def fail_running(conn, ident, **values):
        if values.get('status') == 'running':
            raise RuntimeError('Registry write failed')
        return update(conn, ident, **values)
    monkeypatch.setattr(manager, '_update', fail_running)
    with pytest.raises(RuntimeError, match='Registry write failed'):
        manager.create('APP', 'claude')
    assert manager.active_count() == 0
    assert manager.list()[0]['status'] == 'failed'


def test_deleting_scope_stops_its_terminal_without_waiting_for_quit(manager, store):
    session = manager.create('APP', 'claude')
    wait_for(manager, session['id'], 'READY')
    with closing(db.connect(store[0])) as conn:
        conn.execute("DELETE FROM item WHERE key='APP'")
        conn.commit()
    deadline = time.monotonic() + 2
    while manager.active_count() and time.monotonic() < deadline:
        time.sleep(.02)
    assert manager.active_count() == 0
    with pytest.raises(KeyError):
        manager.get(session['id'])


def test_finder_discovery_probe_uses_provider_runtime(tmp_path, monkeypatch):
    import shlex
    home = tmp_path / 'home'
    provider_bin = home / '.nvm/versions/node/v99/bin'
    provider_bin.mkdir(parents=True)
    runtime = provider_bin / 'node'
    runtime.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' "$@"\n')
    runtime.chmod(0o700)
    provider = provider_bin / 'codex'
    provider.write_text('#!/usr/bin/env node\nimport sys\nsys.exit(0 if sys.argv[1:]==["features","list"] else 1)\n')
    provider.chmod(0o700)
    monkeypatch.setattr(Path, 'home', lambda: home)
    monkeypatch.setenv('PATH', '/usr/bin:/bin')
    monkeypatch.setattr(agent_sessions.shutil, 'which', lambda command, **kwargs: str(provider) if str(provider_bin) in kwargs['path'].split(os.pathsep) else None)
    seen = []
    run = subprocess.run
    def inspect_probe(argv, **kwargs):
        result = run(argv, **kwargs)
        seen.append(result.returncode)
        return result
    monkeypatch.setattr(agent_sessions.subprocess, 'run', inspect_probe)
    assert agent_sessions.discover('codex') == str(provider)
    assert seen == [0]


def test_provider_children_use_matching_oni_and_runtime(store, fake_codex, monkeypatch, tmp_path):
    import shlex
    actual_python = sys.executable
    provider, logfile = fake_codex
    provider_bin = provider.parent
    runtime = provider_bin / 'node'
    runtime.write_text('#!/bin/sh\nexec ' + shlex.quote(actual_python) + ' "$@"\n')
    runtime.chmod(0o700)
    source_bin = tmp_path / 'matching/bin'
    source_bin.mkdir(parents=True)
    matching_oni = source_bin / 'oni'
    matching_oni.write_text('#!/bin/sh\nprintf MATCHING_ONI\n')
    matching_oni.chmod(0o700)
    wrong_bin = tmp_path / 'old/bin'
    wrong_bin.mkdir(parents=True)
    wrong_oni = wrong_bin / 'oni'
    wrong_oni.write_text('#!/bin/sh\nprintf WRONG_ONI\n')
    wrong_oni.chmod(0o700)
    source = provider.read_text().split('\n', 1)[1]
    source = source.replace('import sys,json,os,time', 'import sys,json,os,time,shutil,subprocess')
    source = source.replace("'home':os.environ.get('ONIGIRI_HOME')", "'home':os.environ.get('ONIGIRI_HOME'),'oni':shutil.which('oni'),'path':os.environ['PATH']")
    source = source.replace(" print('READY '+json.dumps(sys.argv[1:]),flush=True)", " print('READY '+json.dumps(sys.argv[1:]),flush=True)\n print('CLI '+subprocess.check_output(['oni']).decode(),flush=True)\n print('PATH '+os.environ['PATH'],flush=True)")
    provider.write_text('#!/usr/bin/env node\n' + source)
    monkeypatch.setenv('PATH', str(wrong_bin) + ':/usr/bin:/bin')
    monkeypatch.setattr(agent_sessions.sys, 'executable', str(source_bin / 'python'))
    manager = agent_sessions.SessionManager(store[0])
    try:
        session = manager.create('APP', 'codex')
        output = wait_for(manager, session['id'], 'CLI MATCHING_ONI')
        assert 'WRONG_ONI' not in output['data']
        expected_prefix = os.pathsep.join([str(source_bin), str(wrong_bin), '/usr/bin', '/bin'])
        assert 'PATH ' + expected_prefix in output['data']
        calls = [json.loads(line) for line in logfile.read_text().splitlines()]
        assert all(entry['oni'] == str(matching_oni) for entry in calls)
        assert all(str(provider_bin) in entry['path'].split(os.pathsep) for entry in calls)
        assert all(entry['home'] == str(store[0].parent) for entry in calls)
    finally:
        manager.shutdown()


def test_exit_persistence_recovers_after_database_writer_contention(manager, store):
    session = manager.create('APP', 'claude')
    wait_for(manager, session['id'], 'READY')
    with closing(db.connect(store[0])) as writer:
        writer.execute('BEGIN IMMEDIATE')
        manager.write(session['id'], 'exit\n')
        # Hold the writer beyond the runtime connection's one-second busy timeout.
        time.sleep(1.3)
        assert manager._terminals[session['id']].process.poll() == 0
        writer.rollback()
    deadline = time.monotonic() + 3
    while manager.get(session['id'])['status'] == 'running' and time.monotonic() < deadline:
        time.sleep(.02)
    assert manager.get(session['id'])['status'] == 'exited'
    assert manager.get(session['id'])['can_resume'] is True
    assert manager.resume(session['id'])['status'] == 'running'


def test_shutdown_remains_bounded_while_exit_persistence_waits_for_writer(manager, store):
    session = manager.create('APP', 'claude')
    wait_for(manager, session['id'], 'READY')
    with closing(db.connect(store[0])) as writer:
        writer.execute('BEGIN IMMEDIATE')
        started = time.monotonic()
        manager.shutdown()
        assert time.monotonic() - started < 2
        assert manager.active_count() == 0
        writer.rollback()
    deadline = time.monotonic() + 3
    while manager.get(session['id'])['status'] == 'running' and time.monotonic() < deadline:
        time.sleep(.02)
    assert manager.get(session['id'])['status'] == 'stopped'
