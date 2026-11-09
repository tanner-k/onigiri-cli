"""Regular shells keep their terminal after child commands exit."""
from contextlib import closing
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from onigiri import agent_sessions, db, items, repos


@pytest.fixture
def shell_store(tmp_path, monkeypatch):
    shell_home = tmp_path / 'shell-home'
    shell_home.mkdir()
    monkeypatch.setenv('HOME', str(shell_home))
    monkeypatch.setenv('ZDOTDIR', str(shell_home))
    monkeypatch.setenv('HISTFILE', str(shell_home / 'history'))
    monkeypatch.delenv('ENV', raising=False)
    monkeypatch.delenv('BASH_ENV', raising=False)
    path = tmp_path / 'shell.db'
    repo = tmp_path / 'repo with spaces'
    repo.mkdir()
    with closing(db.connect(path)) as conn:
        db.init_schema(conn)
        registered = repos.add_repo(conn, repo)
        project = items.create_item(conn, kind='project', title='Shell playground', project_slug='APP')
        items.update_item(conn, project.key, expected_revision=project.revision, repo_id=registered.id)
        epic = items.create_item(conn, kind='epic', parent_key=project.key, title='Release')
        story = items.create_item(conn, kind='story', parent_key=epic.key, title='Shell')
        task = items.create_item(conn, kind='task', parent_key=story.key, title='Commands')
    return path, repo, task.key


@pytest.fixture
def shell_executable():
    # Keep zsh coverage on macOS and exercise the POSIX fallback on Linux.
    return next(shell for shell in ('/bin/zsh', '/bin/sh')
                if Path(shell).is_file() and os.access(shell, os.X_OK))


@pytest.fixture
def shell_manager(shell_store, shell_executable, monkeypatch):
    # Normal login/interactive shell with disposable per-user startup files.
    original = agent_sessions.discover
    monkeypatch.setattr(agent_sessions, 'discover', lambda provider: shell_executable if provider == 'shell' else original(provider))
    manager = agent_sessions.SessionManager(shell_store[0])
    yield manager
    manager.shutdown()


def wait_for(manager, ident, marker):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        output = manager.output(ident)
        if marker in output['data']:
            return output
        time.sleep(.02)
    pytest.fail(f'missing {marker!r}: {output!r}')


def wait_exited(manager, ident):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        session = manager.get(ident)
        if session['status'] != 'running':
            return session
        time.sleep(.02)
    pytest.fail(f'shell did not exit: {session!r}')


def test_shell_stays_available_after_child_then_exits_without_conversation(shell_manager, shell_store, monkeypatch):
    def forbidden(*args):
        pytest.fail('shell must not create model context or a managed conversation')
    monkeypatch.setattr(shell_manager, '_context', forbidden)
    monkeypatch.setattr(shell_manager, '_native_id', forbidden)
    session = shell_manager.create('APP', 'shell', task_key=shell_store[2])
    ident = session['id']
    assert session['native_id'] is None and session['can_resume'] is False
    assert session['project_key'] == 'APP' and session['task_key'] == shell_store[2]
    process = shell_manager._terminals[ident].process
    shell_manager.write(ident, 'printf "\\nSHELL_CWD:%s\\n" "$PWD"\n')
    wait_for(shell_manager, ident, '\r\nSHELL_CWD:' + str(shell_store[1]))
    shell_manager.write(ident, '/bin/sh -c "exit 7"; printf "\\nCHILD_RETURN:%s\\n" "$?"\n')
    wait_for(shell_manager, ident, '\r\nCHILD_RETURN:7')
    assert shell_manager._terminals[ident].process is process
    shell_manager.resize(ident, 111, 33)
    shell_manager.write(ident, 'printf "\\nSIZE:"; stty size\n')
    wait_for(shell_manager, ident, '\r\nSIZE:33 111')
    shell_manager.write(ident, 'exit\n')
    exited = wait_exited(shell_manager, ident)
    assert exited['status'] == 'exited' and exited['exit_code'] == 0
    assert exited['can_resume'] is False
    with pytest.raises(RuntimeError, match='conversation'):
        shell_manager.resume(ident)
    fresh = shell_manager.create('APP', 'shell', cwd=session['cwd'], task_key=session['task_key'])
    assert fresh['id'] != ident and fresh['cwd'] == session['cwd']
    assert fresh['native_id'] is None and fresh['status'] == 'running'


def test_shell_rejects_opening_prompt_before_any_process_or_row(shell_manager):
    with pytest.raises(ValueError, match='[Pp]rompt|[Oo]pening request'):
        shell_manager.create('APP', 'shell', prompt='touch unexpected')
    assert shell_manager.list() == []
    assert shell_manager.active_count() == 0


def test_preferred_provider_uses_latest_created_session_and_survives_restart(shell_manager, shell_store, shell_executable, monkeypatch):
    monkeypatch.setattr(agent_sessions, 'discover', lambda provider: shell_executable if provider == 'shell' else None)
    assert shell_manager.capabilities()['preferred_provider'] is None
    session = shell_manager.create('APP', 'shell')
    shell_manager.stop(session['id'])
    shell_manager.shutdown()
    with closing(db.connect(shell_store[0])) as conn:
        # Same timestamps are common: the last inserted launch wins, not UUID order.
        stamp = conn.execute('SELECT created_at FROM agent_session WHERE id=?', (session['id'],)).fetchone()[0]
        conn.execute("INSERT INTO agent_session (id,item_key,provider,cwd,native_id,status,created_at,updated_at) VALUES ('aaa','APP','claude',?,NULL,'failed',?,?)", (str(shell_store[1]), stamp, stamp))
        conn.commit()
    reopened = agent_sessions.SessionManager(shell_store[0])
    try:
        capabilities = reopened.capabilities()
        assert capabilities['preferred_provider'] == 'claude'
        shell = next(p for p in capabilities['providers'] if p['id'] == 'shell')
        assert shell['available'] and shell['executable'] == shell_executable
    finally:
        reopened.shutdown()


@pytest.mark.parametrize(('platform', 'fallback'), [('darwin', '/bin/zsh'), ('linux', '/bin/sh')])
def test_shell_discovery_uses_account_shell_and_falls_back(monkeypatch, tmp_path, platform, fallback):
    import pwd
    monkeypatch.setattr(agent_sessions, 'sys', SimpleNamespace(platform=platform, executable=sys.executable))
    # Test both platform defaults even when one is absent on the test host.
    real_is_file, real_access = Path.is_file, os.access
    monkeypatch.setattr(Path, 'is_file', lambda path: str(path) == fallback or real_is_file(path))
    monkeypatch.setattr(os, 'access', lambda path, mode: str(path) == fallback or real_access(path, mode))
    configured = tmp_path / 'custom-shell'
    configured.write_text('#!/bin/sh\nexec /bin/sh "$@"\n')
    configured.chmod(0o700)
    monkeypatch.setattr(pwd, 'getpwuid', lambda uid: SimpleNamespace(pw_shell=str(configured)))
    assert agent_sessions.discover('shell') == str(configured)
    monkeypatch.setattr(pwd, 'getpwuid', lambda uid: SimpleNamespace(pw_shell='relative-shell'))
    assert agent_sessions.discover('shell') == fallback
    monkeypatch.setattr(pwd, 'getpwuid', lambda uid: SimpleNamespace(pw_shell=str(tmp_path)))
    assert agent_sessions.discover('shell') == fallback
    monkeypatch.setattr(agent_sessions.os, 'access', lambda *args: False)
    assert agent_sessions.discover('shell') is None


def alive(pid):
    result = subprocess.run(['/bin/ps', '-o', 'stat=', '-p', str(pid)], text=True, capture_output=True)
    return bool(result.stdout.strip()) and not result.stdout.strip().startswith('Z')


@pytest.mark.parametrize('action', ['stop', 'shutdown'])
def test_shell_cleanup_stops_foreground_and_background_jobs_only(shell_manager, tmp_path, action):
    worker = tmp_path / 'job.py'
    worker.write_text('import os,signal,sys,time\nfrom pathlib import Path\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\nsignal.signal(signal.SIGHUP,signal.SIG_IGN)\nPath(sys.argv[1]).write_text(str(os.getpid()))\nwhile True:time.sleep(.1)\n')
    bg, fg = tmp_path / 'background.pid', tmp_path / 'foreground.pid'
    unrelated = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(100)'], start_new_session=True)
    pids = []
    try:
        session = shell_manager.create('APP', 'shell')
        shell_pid = shell_manager._terminals[session['id']].process.pid
        command = f'{shlex.quote(sys.executable)} {shlex.quote(str(worker))}'
        shell_manager.write(session['id'], f'{command} {shlex.quote(str(bg))} &\n{command} {shlex.quote(str(fg))}\n')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (bg.exists() and fg.exists()):
            time.sleep(.02)
        assert bg.exists() and fg.exists()
        pids = [int(bg.read_text()), int(fg.read_text())]
        assert all(os.getsid(pid) == shell_pid for pid in pids)
        assert all(os.getpgid(pid) != shell_pid for pid in pids)
        started = time.monotonic()
        if action == 'stop':
            shell_manager.stop(session['id'])
        else:
            shell_manager.shutdown()
        assert time.monotonic() - started < 3
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and any(alive(pid) for pid in pids):
            time.sleep(.02)
        assert not any(alive(pid) for pid in pids)
        assert unrelated.poll() is None
        assert shell_manager.active_count() == 0
    finally:
        for path in (bg, fg):
            if path.exists():
                try:
                    os.kill(int(path.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass
        unrelated.kill()
        unrelated.wait(timeout=2)


def test_shell_exit_cleans_stubborn_background_job_after_leader_ends(shell_manager, tmp_path):
    worker = tmp_path / 'background.py'
    marker = tmp_path / 'background.pid'
    worker.write_text('import os,signal,sys,time\nfrom pathlib import Path\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\nsignal.signal(signal.SIGHUP,signal.SIG_IGN)\nPath(sys.argv[1]).write_text(str(os.getpid()))\nwhile True:time.sleep(.1)\n')
    pid = None
    try:
        session = shell_manager.create('APP', 'shell')
        shell_manager.write(session['id'], f'{shlex.quote(sys.executable)} {shlex.quote(str(worker))} {shlex.quote(str(marker))} &\n')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not marker.exists():
            time.sleep(.02)
        assert marker.exists()
        pid = int(marker.read_text())
        shell_manager.write(session['id'], 'exit\nexit\n')
        wait_exited(shell_manager, session['id'])
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and alive(pid):
            time.sleep(.02)
        assert not alive(pid)
    finally:
        if pid is not None:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_shell_stop_reports_process_enumeration_failure(shell_manager, monkeypatch):
    session = shell_manager.create('APP', 'shell')
    shell_manager.write(session['id'], 'printf "\\nREADY_FOR_STOP\\n"\n')
    wait_for(shell_manager, session['id'], '\r\nREADY_FOR_STOP')
    original = agent_sessions.subprocess.run
    def denied(argv, **kwargs):
        if argv[0] == '/bin/ps':
            raise OSError('process enumeration unavailable')
        return original(argv, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(agent_sessions.subprocess, 'run', denied)
        with pytest.raises(RuntimeError, match='shell jobs'):
            shell_manager.stop(session['id'])
        assert shell_manager.active_count() == 1
        shell_manager.write(session['id'], 'printf "\\nSTILL_USABLE\\n"\n')
        wait_for(shell_manager, session['id'], '\r\nSTILL_USABLE')
    shell_manager.stop(session['id'])
    assert shell_manager.active_count() == 0


@pytest.mark.parametrize('executable', ['/bin/csh', '/bin/tcsh'])
def test_configured_csh_login_shell_is_interactive(shell_manager, monkeypatch, executable):
    if not Path(executable).is_file():
        pytest.skip('csh is not installed on this platform')
    monkeypatch.setattr(agent_sessions, 'discover', lambda provider: executable)
    session = shell_manager.create('APP', 'shell')
    shell_manager.write(session['id'], 'echo CSH_READY:$?loginsh\n')
    wait_for(shell_manager, session['id'], '\r\nCSH_READY:1')
    assert shell_manager.active_count() == 1


def test_shutdown_attempts_every_shell_when_process_enumeration_fails(shell_manager, monkeypatch):
    sessions = [shell_manager.create('APP', 'shell') for _ in range(2)]
    for session in sessions:
        shell_manager.write(session['id'], 'printf "\\nREADY_FOR_STOP\\n"\n')
        wait_for(shell_manager, session['id'], '\r\nREADY_FOR_STOP')
    original = agent_sessions.subprocess.run
    def denied(argv, **kwargs):
        if argv[0] == '/bin/ps':
            raise OSError('process enumeration unavailable')
        return original(argv, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(agent_sessions.subprocess, 'run', denied)
        with pytest.raises(RuntimeError, match='shell jobs'):
            shell_manager.shutdown()
        assert shell_manager.active_count() == 0
        assert all(shell_manager._terminals[s['id']].fd == -1 for s in sessions)
        assert all(shell_manager.get(s['id'])['status'] == 'failed' for s in sessions)


def test_failed_final_stop_signal_keeps_live_shell_usable(shell_manager, monkeypatch):
    session = shell_manager.create('APP', 'shell')
    shell_manager.write(session['id'], 'trap "" TERM; printf "\\nREADY_FOR_STOP\\n"\n')
    wait_for(shell_manager, session['id'], '\r\nREADY_FOR_STOP')
    original = agent_sessions.subprocess.run
    listings = 0
    def denied_later(argv, **kwargs):
        nonlocal listings
        if argv[0] == '/bin/ps':
            listings += 1
            if listings > 1:
                raise OSError('process enumeration unavailable')
        return original(argv, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(agent_sessions.subprocess, 'run', denied_later)
        with pytest.raises(RuntimeError, match='shell jobs'):
            shell_manager.stop(session['id'])
        shell_manager.write(session['id'], 'printf "\\nSTILL_USABLE\\n"\n')
        wait_for(shell_manager, session['id'], '\r\nSTILL_USABLE')
    shell_manager.stop(session['id'])


def test_failed_shell_registration_cleans_process_when_enumeration_fails(shell_manager, monkeypatch):
    original_update = shell_manager._update
    original_run = agent_sessions.subprocess.run
    original_popen = agent_sessions.subprocess.Popen
    processes = []
    def fail_registration(conn, ident, **values):
        if values.get('status') == 'running':
            raise RuntimeError('registration failed')
        return original_update(conn, ident, **values)
    def denied(argv, **kwargs):
        if argv[0] == '/bin/ps':
            raise OSError('process enumeration unavailable')
        return original_run(argv, **kwargs)
    def capture(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        processes.append(process)
        return process
    try:
        with monkeypatch.context() as patch:
            patch.setattr(shell_manager, '_update', fail_registration)
            patch.setattr(agent_sessions.subprocess, 'run', denied)
            patch.setattr(agent_sessions.subprocess, 'Popen', capture)
            with pytest.raises(RuntimeError):
                shell_manager.create('APP', 'shell')
        assert all(process.poll() is not None for process in processes)
        assert not shell_manager._terminals
        assert shell_manager.list()[0]['status'] == 'failed'
        assert 'shell jobs' in shell_manager.list()[0]['error']
    finally:
        for process in processes:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
        for terminal in shell_manager._terminals.values():
            if terminal.thread is None and terminal.fd >= 0:
                os.close(terminal.fd)
        shell_manager._terminals = {key:value for key,value in shell_manager._terminals.items() if value.thread is not None}
