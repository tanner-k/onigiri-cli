"""Direct core compatibility checks; opens only a disposable TemporaryDirectory DB."""
from __future__ import annotations

import hashlib
import importlib.metadata
import inspect
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from onigiri import config, db, docs, events, items, query, runner, search


ROOT = Path(__file__).resolve().parents[4]
OUTPUT = Path(__file__).with_name("core-result.json")
ACTOR = 'agent:claude-connector'
API = {
    'search_items': search.search_text,
    'list_tasks': query.list_items,
    'get_item': items.require_item,
    'add_task': items.create_item,
    'capture_note': docs.create_note,
    'set_status': items.update_item,
}
RESULT = {
    'scope': 'Direct core APIs only; no MCP transport, auth, wrapper or live-store tests',
    'status': 'running', 'checks': [], 'expected_core_gaps': [],
}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def check(name, operation):
    try:
        details = operation()
        RESULT['checks'].append({'name': name, 'status': 'passed', 'details': details})
    except Exception as exc:
        RESULT['checks'].append({'name': name, 'status': 'failed', 'error_type': type(exc).__name__, 'message': str(exc)})
        raise


def assert_that(condition, message):
    if not condition:
        raise AssertionError(message)


def expected_error(exception_type, operation):
    try:
        operation()
    except exception_type as exc:
        return type(exc).__name__
    raise AssertionError(f'Expected {exception_type.__name__}')


def state(conn):
    # In-memory comparison only: never publish private fixture claim tokens.
    return {
        name: [tuple(row) for row in conn.execute(f'SELECT * FROM {name} ORDER BY id')]
        for name in ('item', 'note', 'event')
    }


def unchanged_error(conn, exception_type, operation):
    before = state(conn)
    exception_name = expected_error(exception_type, operation)
    assert_that(state(conn) == before, 'Refused call changed item/note/event rows')
    return {'exception': exception_name, 'item_note_events_unchanged': True}


def add_na_evidence(conn, key):
    current = items.require_item(conn, key)
    return items.record_test_result(
        conn, key,
        runner.TestRun(status='none', argv=(), returncode=None, stdout='', stderr='',
                       timed_out=False, duration_s=0.0, reason='disposable documentation probe'),
        expected_revision=current.revision, actor=ACTOR,
        evidence={
            'source': 'not_applicable', 'outcome': 'not_applicable',
            'target': current.test_target, 'argv': None, 'started_at': None,
            'finished_at': None, 'duration_s': None, 'repository': None,
            'worktree': None, 'commit': None, 'dirty': None,
            'source_fingerprint_before': None, 'source_fingerprint_after': None,
            'reason': 'disposable documentation probe', 'ci_run_url': None,
            'ci_run_id': None,
        },
    )


def probe(conn, path):
    assert_that(conn.execute('PRAGMA user_version').fetchone()[0] == db.SCHEMA_VERSION, 'Fixture schema mismatch')
    db.validate_schema_version(conn)
    RESULT['core_schema_version'] = db.SCHEMA_VERSION
    RESULT['fixture_pragmas'] = {
        name: conn.execute(f'PRAGMA {name}').fetchone()[0]
        for name in ('foreign_keys', 'journal_mode', 'busy_timeout')
    }
    project = items.create_item(conn, kind='project', title='MCP probe', project_slug='PROBE', actor=ACTOR)
    epic = items.create_item(conn, kind='epic', title='MCP probe epic', parent_key=project.key, actor=ACTOR)
    story = items.create_item(conn, kind='story', title='MCP probe story', parent_key=epic.key, actor=ACTOR)

    def task(title='MCP compatibility task', **kwargs):
        return items.create_item(conn, kind='task', parent_key=story.key, title=title, actor=ACTOR, **kwargs)

    first = task(body='Fixture body', due='2026-12-31')
    note = docs.create_note(conn, title='MCP compatibility note', body='Fixture note', kind='inbox', actor=ACTOR)
    check('six_api_mappings', lambda: six_api_checks(conn, story.key, first, note))

    current = items.require_item(conn, first.key)
    check('missing_revision_refused', lambda: unchanged_error(conn, items.RevisionConflict,
          lambda: items.update_item(conn, first.key, status='waiting', actor=ACTOR)))
    check('bool_revision_refused', lambda: unchanged_error(conn, items.RevisionConflict,
          lambda: items.update_item(conn, first.key, status='waiting', expected_revision=True, actor=ACTOR)))
    check('stale_revision_refused', lambda: unchanged_error(conn, items.RevisionConflict,
          lambda: items.update_item(conn, first.key, status='waiting', expected_revision=current.revision - 1, actor=ACTOR)))
    check('invalid_status_refused', lambda: unchanged_error(conn, sqlite3.IntegrityError,
          lambda: items.update_item(conn, first.key, status='not-a-status', expected_revision=current.revision, actor=ACTOR)))
    check('wrong_parent_refused', lambda: unchanged_error(conn, sqlite3.IntegrityError,
          lambda: items.create_item(conn, kind='task', parent_key=epic.key, title='Wrong parent', actor=ACTOR)))
    conn.rollback()  # A failed INSERT may leave its transaction open.
    check('missing_item_refused', lambda: unchanged_error(conn, KeyError,
          lambda: items.require_item(conn, 'PROBE-999999')))

    check('done_without_evidence_refused', lambda: unchanged_error(conn, items.DoneGateError,
          lambda: items.update_item(conn, first.key, status='done', expected_revision=current.revision, actor=ACTOR)))
    green = items.update_item(conn, first.key, test_status='green', expected_revision=current.revision, actor=ACTOR)
    check('green_label_is_not_completion_evidence', lambda: unchanged_error(conn, items.DoneGateError,
          lambda: items.update_item(conn, first.key, status='done', expected_revision=green.revision, actor=ACTOR)))
    verified = add_na_evidence(conn, first.key)
    complete = items.update_item(conn, first.key, status='done', expected_revision=verified.revision, actor=ACTOR)
    check('matching_not_applicable_evidence_allows_done', lambda: assert_that(complete.status == 'done', 'Completion failed'))

    # Core intentionally does not reassess an unchanged done status.
    changed_scope = items.update_item(conn, first.key, test_target='docs/changed.md', expected_revision=complete.revision, actor=ACTOR)
    assert_that(items.assess_completion_evidence(conn, changed_scope).state == 'stale', 'Fixture evidence should be stale')
    before = state(conn)
    no_op = items.update_item(conn, first.key, status='done', expected_revision=changed_scope.revision, actor=ACTOR)
    check('already_done_noop_preserves_revision_and_events', lambda: assert_that(
        no_op.revision == changed_scope.revision and state(conn) == before, 'No-op changed rows'))
    RESULT['expected_core_gaps'].append({'name': 'done_noop_does_not_reverify', 'observed': True,
        'adapter_action': 'Report stored status, not newly verified completion'})

    claimed = task('MCP active claim fixture')
    active = items.claim(conn, claimed.key, expected_revision=claimed.revision,
                         owner=ACTOR, session='temporary-core-probe', lease_seconds=60)
    check('active_claim_refuses_status_and_noop_without_credentials', lambda: active_claim_checks(conn, active))
    expired = task('MCP expired claim fixture')
    expired_claim = items.claim(conn, expired.key, expected_revision=expired.revision,
                               owner=ACTOR, session='temporary-expired-probe', lease_seconds=1,
                               at='2000-01-01T00:00:00')
    check('expired_claim_still_refuses_status', lambda: unchanged_error(conn, items.ClaimError,
          lambda: items.update_item(conn, expired.key, status='working', expected_revision=expired_claim.item.revision, actor=ACTOR)))

    # These are observations of deliberate core breadth, not adapter behavior.
    completed_story = items.update_item(conn, story.key, status='done', expected_revision=story.revision, actor=ACTOR)
    check('core_accepts_non_task_status_change', lambda: assert_that(completed_story.status == 'done', 'Expected non-task core update'))
    RESULT['expected_core_gaps'].append({'name': 'status_not_task_only', 'observed': True,
        'adapter_action': 'Reject non-task set_status inputs before core mutation'})

    for n in range(55):
        task(f'MCP bounded result {n}')
    check('positive_limits_and_safe_punctuation', lambda: limit_checks(conn, story.key))
    invalid_text = task('   ', due='not-a-date')
    check('core_accepts_blank_title_and_invalid_date', lambda: assert_that(
        invalid_text.title == '   ' and invalid_text.due == 'not-a-date', 'Expected raw core text fields'))
    RESULT['expected_core_gaps'].append({'name': 'title_date_and_text_bounds_not_validated', 'observed': True,
        'adapter_action': 'Strict blank/title/date/body/search validation at tool boundary'})

    check('create_event_failure_rolls_back_on_caller_cleanup', lambda: creation_failure_checks(conn, story.key))
    check('fixed_actor_on_all_successful_fixture_mutations', lambda: assert_that(
        {row[0] for row in conn.execute('SELECT DISTINCT actor FROM event')} == {ACTOR}, 'Actor mismatch'))
    with db.connect(path, read_only=True) as read_conn:
        db.validate_schema_version(read_conn)
        assert_that(items.require_item(read_conn, first.key).key == first.key, 'Read-only lookup failed')
        check('read_only_connection_refuses_write', lambda: expected_error(sqlite3.OperationalError,
              lambda: items.create_item(read_conn, kind='task', parent_key=story.key, title='Read-only forbidden', actor=ACTOR)))
    read_conn.close()


def six_api_checks(conn, story_key, first, note):
    hits = search.search_text(conn, 'MCP compatibility', limit=10)
    assert_that(any(h.ident == first.key for h in hits) and any(h.ident == note.slug for h in hits), 'Search missing task/note')
    rows = query.list_items(conn, kind='task', under=story_key, status='backlog', limit=20)
    assert_that(any(r.key == first.key for r in rows), 'Task list missing created task')
    fetched = items.require_item(conn, first.key)
    assert_that(fetched.revision == 1 and fetched.due == '2026-12-31', 'Item mapping mismatch')
    assert_that(note.kind == 'inbox', 'Inbox mapping mismatch')
    changed = items.update_item(conn, first.key, status='working', expected_revision=fetched.revision, actor=ACTOR)
    assert_that(changed.status == 'working' and changed.revision == 2, 'Status mapping mismatch')
    event_fields = [r[0] for r in conn.execute('SELECT field FROM event WHERE item_key=? ORDER BY id', (first.key,))]
    assert_that(event_fields == ['created', 'status', 'revision'], 'Expected create/status/revision events')
    return {'mappings': list(API), 'task_initial_revision': 1, 'task_updated_revision': 2, 'task_event_fields': event_fields, 'note_kind': note.kind}


def active_claim_checks(conn, result):
    for status in ('working', result.item.status):
        unchanged_error(conn, items.ClaimError, lambda: items.update_item(
            conn, result.item.key, status=status, expected_revision=result.item.revision, actor=ACTOR))
    assert_that(not hasattr(result.item, 'claim_token'), 'Item exposes claim token')
    assert_that(result.claim_token not in json.dumps([tuple(row) for row in conn.execute('SELECT * FROM event')]), 'Event exposes claim token')
    return {'status_refused': True, 'noop_refused': True, 'item_and_events_hide_token': True}


def limit_checks(conn, story_key):
    count = len(query.list_items(conn, kind='task', under=story_key, limit=-1))
    assert_that(count > 50, 'Fixture needs more than 50 tasks')
    assert_that(len(query.list_items(conn, kind='task', under=story_key, limit=3)) == 3, 'Positive list limit failed')
    assert_that(len(query.list_items(conn, kind='task', under=story_key, limit=True)) == 1, 'Expected bool accepted by core query')
    assert_that(query.list_items(conn, kind='task', under=story_key, status='bogus') == [], 'Expected unvalidated list status')
    assert_that(search.search_text(conn, '" ( ) : *', limit=10) == [], 'Punctuation search failed')
    assert_that(len(search.search_text(conn, 'MCP bounded', limit=3)) == 3, 'Positive search limit failed')
    negative_search_count = len(search.search_text(conn, 'MCP bounded', limit=-1))
    assert_that(negative_search_count > 25, 'Expected negative search limit to exceed cap')
    RESULT['expected_core_gaps'].append({'name': 'limits_and_filter_status_need_schema_validation',
        'observed': {'negative_list_count': count, 'negative_search_count': negative_search_count,
                     'bool_limit_accepted': True, 'unknown_filter_status_returns_empty': True},
        'adapter_action': 'Strict positive integer bounds and enum validation; no min(limit, cap) alone'})
    return {'positive_list_and_search_limit': 3, 'punctuation_returns_empty': True}


def creation_failure_checks(conn, story_key):
    for create in (
        lambda: items.create_item(conn, kind='task', parent_key=story_key, title='Injected task failure', actor=ACTOR),
        lambda: docs.create_note(conn, title='Injected note failure', kind='inbox', actor=ACTOR),
    ):
        before = state(conn)
        with patch.object(events, 'record', side_effect=RuntimeError('disposable injected event failure')):
            expected_error(RuntimeError, create)
        assert_that(conn.in_transaction, 'Expected caller-cleanup responsibility after create failure')
        conn.rollback()
        assert_that(state(conn) == before, 'Rollback did not remove partial creation')
    RESULT['expected_core_gaps'].append({'name': 'create_failure_needs_caller_cleanup', 'observed': True,
        'adapter_action': 'Rollback and close failed request connection before returning MCP error'})
    return {'item_and_note_rollback_verified': True}


def main():
    assert_that(Path(items.__file__).resolve().is_relative_to(ROOT), 'Probe imported a different Onigiri checkout')
    RESULT.update({
        'python': sys.version, 'python_executable': sys.executable,
        'sqlite': sqlite3.sqlite_version,
        'distribution': {'name': 'onigiri-cli', 'version': importlib.metadata.version('onigiri-cli')},
        'checkout': str(ROOT),
        'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'api': {}, 'files': {},
        'not_tested': ['MCP schemas/registration/protocol', 'GitHub OAuth or Funnel', 'live store',
                       'real simultaneous create race', 'local/CI executable test provenance',
                       'transport response-loss recovery'],
    })
    for tool_name, function in API.items():
        source = inspect.getsource(function)
        source_path = Path(inspect.getsourcefile(function)).resolve()
        RESULT['api'][tool_name] = {
            'function': f'{function.__module__}.{function.__name__}',
            'signature': str(inspect.signature(function)),
            'source_file': str(source_path.relative_to(ROOT)),
            'source_line': inspect.getsourcelines(function)[1],
            'source_sha256': digest(source.encode()),
        }
    for name in ('items.py', 'query.py', 'search.py', 'docs.py', 'models.py', 'db.py', 'schema.sql', 'keys.py'):
        file = ROOT / 'src/onigiri' / name
        RESULT['files'][str(file.relative_to(ROOT))] = digest(file.read_bytes())
    with TemporaryDirectory(prefix='oni-mcp-core-probe-', dir='/private/tmp') as temporary:
        path = Path(temporary) / 'onigiri.db'
        with patch.dict(os.environ, {'ONIGIRI_HOME': temporary}), patch.object(
            config, 'db_path', side_effect=AssertionError('Store path resolution is forbidden in this probe')
        ):
            conn = db.connect(path)
            try:
                db.init_schema(conn)  # Fixture setup only: explicitly disposable path.
                probe(conn, path)
            finally:
                conn.close()
    RESULT['fixture_removed'] = not Path(temporary).exists()
    RESULT['status'] = 'passed'


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        RESULT['status'] = 'failed'
        RESULT['error'] = {'type': type(exc).__name__, 'message': str(exc)}
    OUTPUT.write_text(json.dumps(RESULT, indent=2) + '\n')
    print(json.dumps({'status': RESULT['status'], 'checks': len(RESULT['checks']),
                      'expected_core_gaps': len(RESULT['expected_core_gaps']), 'result': str(OUTPUT)}))
    raise SystemExit(0 if RESULT['status'] == 'passed' else 1)
