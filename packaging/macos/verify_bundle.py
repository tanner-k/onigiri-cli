"""Exercise the actual frozen executables away from source, using disposable data."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid


def verify(app: Path) -> None:
    app = app.resolve()
    executable = app / 'Contents/MacOS/Onigiri'
    cli = app / 'Contents/MacOS/oni'
    with tempfile.TemporaryDirectory(prefix='onigiri-bundle-check-') as directory:
        env = dict(os.environ, ONIGIRI_HOME=str(Path(directory) / 'store'), TMPDIR=directory)
        env.pop('PYTHONPATH', None)
        env.pop('PYTHONHOME', None)

        def run(*args: str, code: int = 0, input_data: str | None = None) -> str:
            result = subprocess.run(args, cwd=directory, env=env, capture_output=True,
                                    text=True, timeout=30, input=input_data)
            if result.returncode != code:
                raise RuntimeError(f'{Path(args[0]).name} returned {result.returncode}: '
                                   f'{result.stderr}\n{result.stdout}')
            return result.stdout

        info = json.loads(run(str(executable), '--check'))
        assert info['resources'] == 'ok'
        assert not Path(env['ONIGIRI_HOME']).exists(), 'self-check created user data'
        assert 'usage:' in run(str(cli), '--help').lower()
        run(str(cli), 'not-a-command', code=2)
        session_id = str(uuid.uuid4())
        hook = {'hook_event_name': 'SessionStart', 'source': 'startup',
                'session_id': session_id, 'cwd': directory}
        assert run(str(cli), 'orient', '--hook', '--host', 'codex',
                   input_data=json.dumps(hook)) == ''
        assert not Path(env['ONIGIRI_HOME']).exists(), 'hook created a missing store'
        created = json.loads(run(str(cli), 'add', '--kind', 'project', '--slug', 'VERIFY',
                                 '--title', 'Frozen bundle verification', '--actor',
                                 'agent:bundle-check', '--json'))
        assert created['key'] == 'VERIFY'
        shown = json.loads(run(str(cli), 'show', 'VERIFY', '--json'))
        assert shown['title'] == 'Frozen bundle verification'
        run('git', 'init', '--quiet', directory)
        run(str(cli), 'repo', 'add', directory, '--actor', 'agent:bundle-check', '--json')
        run(str(cli), 'set', 'VERIFY', '--repo', directory, '--expected-revision',
            str(shown['revision']), '--actor', 'agent:bundle-check', '--json')
        run(str(cli), 'add', '--kind', 'epic', '--parent', 'VERIFY', '--title',
            'Frozen session hooks', '--actor', 'agent:bundle-check', '--json')
        context = json.loads(run(str(cli), 'orient', '--hook', '--host', 'codex',
                                 input_data=json.dumps(hook)))['hookSpecificOutput']
        assert context['hookEventName'] == 'SessionStart'
        assert 'project VERIFY' in context['additionalContext']
        assert len(context['additionalContext']) <= 2000
        hook = {'hook_event_name': 'UserPromptSubmit', 'session_id': session_id,
                'cwd': directory, 'prompt': 'session hooks'}
        context = json.loads(run(str(cli), 'orient', '--hook', '--host', 'codex',
                                 input_data=json.dumps(hook)))['hookSpecificOutput']
        assert context['hookEventName'] == 'UserPromptSubmit'
        assert 'Frozen session hooks' in context['additionalContext']
        assert len(context['additionalContext']) <= 6000
        assert run(str(cli), 'orient', '--hook', '--host', 'codex',
                   input_data=json.dumps(hook)) == '', 'repeated prompt emitted context'
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        with tempfile.TemporaryFile(mode='w+') as log:
            server = subprocess.Popen([str(cli), 'serve', '--port', str(port)],
                                      cwd=directory, env=env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 15
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                while True:
                    try:
                        with opener.open(f'http://127.0.0.1:{port}/item/VERIFY', timeout=1) as response:
                            assert 'Frozen bundle verification' in response.read().decode()
                        break
                    except (urllib.error.URLError, TimeoutError):
                        if server.poll() is not None or time.monotonic() > deadline:
                            log.seek(0)
                            raise RuntimeError(f'Bundled oni serve did not start: {log.read()}')
                        time.sleep(.1)
                for asset in ('app.js', 'workspace.js', 'workspace.css', 'sessions.js', 'sessions.css', 'vendor/xterm.js',
                              'vendor/xterm.css', 'vendor/addon-fit.js'):
                    with opener.open(f'http://127.0.0.1:{port}/static/{asset}', timeout=2) as response:
                        assert response.status == 200 and len(response.read()) > 100
                with opener.open(f'http://127.0.0.1:{port}/workspace/items/VERIFY?edit=1', timeout=2) as response:
                    fragment = json.load(response)
                    assert fragment['key'] == fragment['project_key'] == 'VERIFY'
                    assert 'item-editor' in fragment['html']
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
                    raise RuntimeError('Bundled server did not stop gracefully')
        print(json.dumps({'bundle': str(app), 'self_check': info,
                          'cli': 'create/read/errors passed', 'web': 'page/assets passed',
                          'hooks': 'missing store/startup/first prompt/dedup passed'}))


if __name__ == '__main__':
    verify(Path(sys.argv[1]))
