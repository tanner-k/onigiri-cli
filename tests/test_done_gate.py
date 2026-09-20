import pytest

from onigiri import items, repos, runner


@pytest.fixture
def task(conn):
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    return items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2")


def _not_applicable(conn, key: str, *, target: str | None = None) -> None:
    item = items.require_item(conn, key)
    items.record_test_result(
        conn,
        key,
        runner.TestRun(
            status="none", argv=(), returncode=None, stdout="", stderr="",
            timed_out=False, duration_s=0.0, reason="documentation only",
        ),
        expected_revision=item.revision,
        evidence={
            "source": "not_applicable", "outcome": "not_applicable",
            "target": target, "argv": None, "started_at": None,
            "finished_at": None, "duration_s": None, "repository": None,
            "worktree": None, "commit": None, "dirty": None,
            "source_fingerprint_before": None, "source_fingerprint_after": None,
            "reason": "documentation only", "ci_run_url": None, "ci_run_id": None,
        },
    )


def test_a_task_with_no_test_cannot_be_done(conn, task) -> None:
    with pytest.raises(items.DoneGateError) as exc:
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done")
    message = str(exc.value)
    assert task.key in message
    assert "oni test" in message


def test_a_red_task_cannot_be_done(conn, task) -> None:
    items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_status="red")
    with pytest.raises(items.DoneGateError, match="red"):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done")


def test_manual_green_status_cannot_mint_completion_evidence(conn, task) -> None:
    items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_status="green")
    with pytest.raises(items.DoneGateError, match="evidence"):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done")


def test_matching_not_applicable_reason_opens_the_done_gate(conn, task) -> None:
    _not_applicable(conn, task.key)
    it = items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done")
    assert it.status == "done"
    assert it.done_at is not None


def test_administrative_edits_do_not_invalidate_matching_evidence(conn, task) -> None:
    _not_applicable(conn, task.key)
    items.update_item(
        conn, task.key, expected_revision=items.require_item(conn, task.key).revision,
        title="Document the login flow",
    )
    assert items.update_item(
        conn, task.key, expected_revision=items.require_item(conn, task.key).revision,
        status="done",
    ).status == "done"


def test_not_applicable_evidence_must_match_a_proposed_target(conn, task) -> None:
    _not_applicable(conn, task.key)
    with pytest.raises(items.DoneGateError, match="scope"):
        items.update_item(
            conn, task.key, expected_revision=items.require_item(conn, task.key).revision,
            test_target="docs/README.md", status="done",
        )


def test_matching_local_pass_opens_the_done_gate(conn, task, tmp_path, monkeypatch) -> None:
    repo = repos.add_repo(conn, tmp_path)
    items.update_item(
        conn, task.key, expected_revision=items.require_item(conn, task.key).revision,
        repo_id=repo.id, test_target="tests/test_login.py",
    )
    source = {
        "worktree": str(tmp_path.resolve()), "commit": "abc123", "dirty": False,
        "fingerprint": "source-fingerprint",
    }
    monkeypatch.setattr(runner, "capture_source_identity", lambda path: source)
    item = items.require_item(conn, task.key)
    items.record_test_result(
        conn, task.key,
        runner.TestRun("green", ("pytest",), 0, "", "", False, 0.1),
        expected_revision=item.revision,
        evidence={
            "source": "local", "outcome": "green", "target": item.test_target,
            "argv": ["pytest"], "started_at": None, "finished_at": None,
            "duration_s": 0.1, "repository": repo.identity, "worktree": source["worktree"],
            "commit": source["commit"], "dirty": source["dirty"],
            "source_fingerprint_before": source["fingerprint"],
            "source_fingerprint_after": source["fingerprint"], "reason": None,
            "ci_run_url": None, "ci_run_id": None,
        },
    )
    assert items.update_item(
        conn, task.key, expected_revision=items.require_item(conn, task.key).revision,
        status="done",
    ).status == "done"


def test_waiting_task_is_not_presented_as_verified(conn, task) -> None:
    _not_applicable(conn, task.key)
    items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="waiting")
    assessment = items.assess_completion_evidence(conn, items.require_item(conn, task.key))
    assert not assessment.verified


def test_a_refused_transition_changes_nothing(conn, task) -> None:
    before_events = conn.execute("SELECT count(*) c FROM event").fetchone()["c"]
    with pytest.raises(items.DoneGateError):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done", title="Renamed")
    after = items.require_item(conn, task.key)
    assert after.status == "backlog"
    assert after.title == "Log in"  # the co-submitted title change did not land
    assert after.done_at is None
    assert conn.execute("SELECT count(*) c FROM event").fetchone()["c"] == before_events


# AUTH is the project, AUTH-1 the epic, AUTH-2 the story, AUTH-3 the task.
@pytest.mark.parametrize("key", ["AUTH", "AUTH-1", "AUTH-2"])
def test_only_tasks_are_gated(conn, task, key: str) -> None:
    it = items.update_item(conn, key, expected_revision=items.require_item(conn, key).revision, status="done")
    assert it.status == "done"


def test_dropping_a_red_task_is_not_gated(conn, task) -> None:
    it = items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="dropped")
    assert it.status == "dropped"


def test_force_without_a_reason_is_refused(conn, task) -> None:
    with pytest.raises(items.DoneGateError, match="reason"):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done", force=True)


def test_force_with_a_blank_reason_is_refused(conn, task) -> None:
    with pytest.raises(items.DoneGateError, match="reason"):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done", force=True, reason="   ")


def test_force_with_a_reason_is_allowed_and_recorded(conn, task) -> None:
    it = items.update_item(
        conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done", force=True,
        reason="flaky CI runner, verified by hand", actor="agent:claude",
    )
    assert it.status == "done"
    row = conn.execute(
        "SELECT old, new, actor FROM event WHERE item_key = ? AND field = 'done_forced'",
        (task.key,),
    ).fetchone()
    assert row["old"] == "none"
    assert row["new"] == "flaky CI runner, verified by hand"
    assert row["actor"] == "agent:claude"


def test_force_on_passing_evidence_still_records_an_override(conn, task) -> None:
    _not_applicable(conn, task.key)
    items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done", force=True, reason="belt and braces")
    row = conn.execute(
        "SELECT 1 FROM event WHERE item_key = ? AND field = 'done_forced'", (task.key,)
    ).fetchone()
    assert row is not None


def test_turning_green_in_the_same_call_does_not_open_the_gate(conn, task) -> None:
    """A green recorded in the same breath as `done` is not evidence.

    The gate reads the *stored* test status, so an agent must record a real run
    first, in its own call, before it can close the task.
    """
    with pytest.raises(items.DoneGateError):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done", test_status="green")


def test_editing_an_already_done_task_does_not_re_trigger_the_gate(conn, task) -> None:
    _not_applicable(conn, task.key)
    items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done")
    items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_status="red")
    it = items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, title="Log in, properly")
    assert it.title == "Log in, properly" and it.status == "done"
