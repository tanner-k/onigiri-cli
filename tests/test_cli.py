import argparse
import inspect
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing

import pytest

from onigiri import cli, config, db, docs, items, links, memory


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path


def run(*args: str) -> int:
    argv = list(args)
    if argv and argv[0] in {"set", "mv", "claim", "renew", "release", "test"} and "--expected-revision" not in argv:
        conn = db.connect(config.db_path())
        try:
            item = items.get_item(conn, argv[1])
        finally:
            conn.close()
        if item is not None:
            argv.extend(("--expected-revision", str(item.revision)))
    return cli.main(argv)


def test_set_requires_an_explicit_revision(home, capsys) -> None:
    cli.main(["add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"])
    assert cli.main(["set", "AUTH", "--status", "working"]) == 2
    assert "expected-revision" in capsys.readouterr().err


def test_add_project_and_show(home, capsys) -> None:
    assert run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH") == 0
    capsys.readouterr()
    assert run("show", "AUTH", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["key"] == "AUTH" and out["kind"] == "project"


def test_backup_copies_an_older_store_without_initializing_or_migrating_it(home, tmp_path, capsys) -> None:
    source = config.db_path()
    conn = db.connect(source)
    try:
        db.init_schema(conn)
        conn.execute("ALTER TABLE item DROP COLUMN last_check")
        conn.execute("ALTER TABLE item DROP COLUMN claim_expires_at")
        conn.execute("ALTER TABLE item DROP COLUMN claim_token")
        conn.execute("ALTER TABLE item DROP COLUMN claim_session")
        conn.execute("ALTER TABLE item DROP COLUMN claim_owner")
        conn.execute("ALTER TABLE item DROP COLUMN revision")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    finally:
        conn.close()
    destination = tmp_path / "copy.db"

    assert run("backup", str(destination), "--json") == 0

    result = json.loads(capsys.readouterr().out)
    assert result["source"] == str(source)
    assert result["destination"] == str(destination)
    for path in (source, destination):
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        finally:
            conn.close()


def test_backup_handles_literal_special_character_home_and_destination_paths(
    home, tmp_path, monkeypatch, capsys
) -> None:
    special_home = home / "home#?%literal"
    monkeypatch.setenv("ONIGIRI_HOME", str(special_home))
    source = config.db_path()
    conn = db.connect(source)
    try:
        db.init_schema(conn)
        conn.execute(
            "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('copied','Copied',?,?)",
            ("2026-08-03T12:00:00", "2026-08-03T12:00:00"),
        )
        conn.commit()
    finally:
        conn.close()
    destination = tmp_path / "copy#?%literal.db"

    assert run("backup", str(destination), "--json") == 0

    result = json.loads(capsys.readouterr().out)
    assert result["source"] == str(source)
    assert result["destination"] == str(destination)
    copied = sqlite3.connect(destination)
    try:
        assert copied.execute("SELECT slug FROM goal").fetchone()[0] == "copied"
    finally:
        copied.close()


def test_add_child_requires_parent(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH") == 0
    capsys.readouterr()
    run("ls", "--kind", "epic", "--json")
    assert json.loads(capsys.readouterr().out)[0]["key"] == "AUTH-1"


def test_show_unknown_key_exits_2(home, capsys) -> None:
    assert run("show", "NOPE-1") == 2
    assert "NOPE-1" in capsys.readouterr().err


def test_set_status(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("set", "AUTH", "--status", "working") == 0
    capsys.readouterr()
    run("show", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)["status"] == "working"


def test_claim_commands_expose_token_only_in_claim_responses(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()

    assert run("claim", "AUTH", "--session", "run-1", "--actor", "agent:one", "--json") == 0
    acquired = json.loads(capsys.readouterr().out)
    token = acquired["claim_token"]
    assert acquired["item"]["claim_owner"] == "agent:one"
    assert token not in json.dumps(acquired["item"])

    assert run("renew", "AUTH", "--session", "run-1", "--claim-token", token,
               "--actor", "agent:one", "--json") == 0
    assert json.loads(capsys.readouterr().out)["claim_token"] == token
    assert run("history", "AUTH", "--json") == 0
    assert token not in capsys.readouterr().out


def test_hyphen_leading_claim_token_works_in_every_claimed_cli_operation(
    home, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(items.secrets, "token_urlsafe", lambda _size: "-leading")
    assert run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH") == 0
    capsys.readouterr()

    assert run("claim", "AUTH", "--session", "run-1", "--actor", "agent:one", "--json") == 0
    token = json.loads(capsys.readouterr().out)["claim_token"]
    assert run("renew", "AUTH", "--session", "run-1", "--claim-token", token,
               "--actor", "agent:one", "--json") == 0
    capsys.readouterr()
    assert run("set", "AUTH", "--status", "working", "--session", "run-1",
               "--claim-token", token, "--actor", "agent:one", "--json") == 0
    capsys.readouterr()
    assert run("release", "AUTH", "--session", "run-1", "--claim-token", token,
               "--actor", "agent:one", "--json") == 0


def test_set_invalid_status_exits_2(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("set", "AUTH", "--status", "nope") == 2


def test_actor_is_recorded(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--actor", "agent:claude")
    capsys.readouterr()
    run("show", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)["key"] == "AUTH"


def test_next_returns_the_actionable_item(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    capsys.readouterr()
    assert run("next", "--kind", "epic", "--json") == 0
    assert json.loads(capsys.readouterr().out)["key"] == "AUTH-1"


def test_next_with_nothing_actionable_exits_1(home, capsys) -> None:
    assert run("next") == 1


def test_json_flag_before_or_after_a_command_has_equivalent_output(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()

    assert run("--json", "show", "AUTH") == 0
    before = json.loads(capsys.readouterr().out)
    assert run("show", "AUTH", "--json") == 0
    after = json.loads(capsys.readouterr().out)

    assert before == after == {**before, "key": "AUTH"}


def test_nested_json_and_actor_flags_preserve_machine_output_and_event_actor(
    home, capsys
) -> None:
    assert run(
        "--actor", "agent:test", "note", "new", "--title", "Design", "--json"
    ) == 0
    note = json.loads(capsys.readouterr().out)

    conn = db.connect(config.db_path())
    try:
        actor = conn.execute(
            "SELECT actor FROM event WHERE note_slug = ?", (note["slug"],)
        ).fetchone()[0]
    finally:
        conn.close()
    assert actor == "agent:test"


def test_note_show_returns_the_full_note_without_writing(home, capsys) -> None:
    body = "第一行\nemoji: 🥟\n" + "λ" * 4_000
    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        note = docs.create_note(
            conn, title="Long Unicode", body=body, kind="decision",
            at="2026-09-06T10:00:00",
        )
        before = {
            "notes": [
                tuple(row) for row in conn.execute(
                    "SELECT slug,title,body,kind,created_at,updated_at FROM note"
                )
            ],
            "events": [tuple(row) for row in conn.execute("SELECT * FROM event")],
        }
    finally:
        conn.close()

    assert run("note", "show", note.slug, "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "id": note.id,
        "slug": "long-unicode",
        "title": "Long Unicode",
        "body": body,
        "kind": "decision",
        "created_at": "2026-09-06T10:00:00",
        "updated_at": "2026-09-06T10:00:00",
    }

    conn = db.connect(config.db_path())
    try:
        after = {
            "notes": [
                tuple(row) for row in conn.execute(
                    "SELECT slug,title,body,kind,created_at,updated_at FROM note"
                )
            ],
            "events": [tuple(row) for row in conn.execute("SELECT * FROM event")],
        }
    finally:
        conn.close()
    assert after == before


def test_note_ls_is_stably_ordered_and_uses_the_default_bound(home, capsys) -> None:
    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        for number in range(21):
            docs.create_note(
                conn, title=f"Note {number:03d}", at="2026-09-06T10:00:00"
            )
    finally:
        conn.close()

    assert run("note", "ls", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [note["slug"] for note in payload] == [
        f"note-{number:03d}" for number in range(20)
    ]
    assert all("body" not in note for note in payload)


def test_note_ls_accepts_a_custom_limit(home, capsys) -> None:
    for number in range(3):
        assert run("note", "new", "--title", f"Note {number}") == 0
        capsys.readouterr()

    assert run("note", "ls", "--limit", "2", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 2
    assert all("body" not in note for note in payload)


@pytest.mark.parametrize("limit", ["0", "201"])
def test_note_ls_rejects_limits_outside_bounds(home, capsys, limit) -> None:
    assert run("note", "ls", "--limit", limit, "--json") == 2
    assert json.loads(capsys.readouterr().out) == {
        "error": "argument --limit: note limit must be an integer from 1 to 200"
    }


def test_note_show_missing_slug_is_a_structured_error(home, capsys) -> None:
    assert run("note", "show", "missing", "--json") == 2
    assert json.loads(capsys.readouterr().out) == {
        "error": "no note with slug 'missing'"
    }


def test_context_is_bounded_scoped_and_read_only(home, capsys) -> None:
    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        project = items.create_item(
            conn, kind="project", title="Auth", project_slug="AUTH",
            body="project context", at="2026-09-06T08:00:00",
        )
        epic = items.create_item(
            conn, kind="epic", title="v1", parent_key=project.key,
            at="2026-09-06T08:01:00",
        )
        story = items.create_item(
            conn, kind="story", title="Session", parent_key=epic.key,
            at="2026-09-06T08:02:00",
        )
        task = items.create_item(
            conn, kind="task", title="Refresh", parent_key=story.key,
            body="criterion: preserve sessions\\n" + "x" * 4_000,
            at="2026-09-06T08:03:00",
        )
        handoff_old = docs.create_note(
            conn, title="Old handoff", body="old", kind="handoff",
            at="2026-09-06T09:00:00",
        )
        handoff_new = docs.create_note(
            conn, title="New handoff", body="handoff " + "y" * 4_000,
            kind="handoff", at="2026-09-06T11:00:00",
        )
        decision = docs.create_note(
            conn, title="Decision", body="keep SQLite", kind="decision",
            at="2026-09-06T10:00:00",
        )
        remembered = memory.record(
            conn, project=project.key, kind="decision", title="Keep SQLite",
            body="One file, no server.", scope=story.key, excerpt="keep SQLite",
            session="S1", at="2026-09-06T10:30:00",
        )
        newest_arbitrary = docs.create_note(
            conn, title="Newest arbitrary", body="not a handoff", kind="log",
            at="2026-09-06T12:00:00",
        )
        evidence = [
            docs.create_note(
                conn, title=f"Evidence {number}", body=f"evidence {number}",
                kind="evidence", at=f"2026-09-06T1{number}:00:00",
            )
            for number in range(3)
        ]
        for note in (handoff_old, handoff_new, decision, newest_arbitrary, *evidence):
            links.create_link(
                conn, note.slug, "documents", task.key,
                src_type="note", dst_type="item", at=note.updated_at,
            )
        blocker = items.create_item(
            conn, kind="task", title="Blocker", parent_key=story.key,
            at="2026-09-06T08:04:00",
        )
        links.create_link(
            conn, blocker.key, "blocks", task.key,
            src_type="item", dst_type="item", at="2026-09-06T12:00:00",
        )
        other_project = items.create_item(
            conn, kind="project", title="Other", project_slug="OTHER",
            at="2026-09-06T08:00:00",
        )
        other_epic = items.create_item(
            conn, kind="epic", title="v1", parent_key=other_project.key,
            at="2026-09-06T08:01:00",
        )
        other_story = items.create_item(
            conn, kind="story", title="Other story", parent_key=other_epic.key,
            at="2026-09-06T08:02:00",
        )
        unrelated = items.create_item(
            conn, kind="task", title="Unrelated", parent_key=other_story.key,
            body="external implementation detail",
            at="2026-09-06T08:03:00",
        )
        links.create_link(
            conn, unrelated.key, "blocks", task.key,
            src_type="item", dst_type="item", at="2026-09-06T12:01:00",
        )
        links.create_link(
            conn, task.key, "blocks", blocker.key,
            src_type="item", dst_type="item", at="2026-09-06T12:02:00",
        )
        for priority in range(3):
            items.update_item(
                conn, task.key, expected_revision=items.require_item(conn, task.key).revision, priority=priority + 1,
                at=f"2026-09-06T13:0{priority}:00",
            )
        before = {
            table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
            for table in ("item", "note", "link", "event")
        }
    finally:
        conn.close()

    assert run("context", task.key, "--limit", "2", "--json") == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["task"]["key"] == task.key
    assert payload["criteria_and_context"] == {
        "text": task.body[:1_000],
        "truncated": True,
        "full_read": f"oni show {task.key} --json",
    }
    assert [item["key"] for item in payload["ancestors"]["items"]] == [
        project.key, epic.key, story.key,
    ]
    assert payload["ancestors"]["truncated"] is False
    assert payload["references"]["handoff"]["slug"] == handoff_new.slug
    assert payload["references"]["handoff"]["body"]["truncated"] is True
    assert payload["references"]["handoff"]["body"]["full_read"] == (
        f"oni note show {handoff_new.slug} --json"
    )
    assert "decision" not in payload["references"]
    decisions = payload["references"]["decisions"]
    assert [m["slug"] for m in decisions["items"]] == [remembered.slug]
    assert decisions["truncated"] is False
    assert decisions["full_read"] == "oni memory ls --project AUTH --state live --json"
    assert payload["references"]["evidence"]["truncated"] is True
    assert len(payload["references"]["evidence"]["items"]) == 2
    blockers = payload["incoming_blockers"]["items"]
    assert [item["key"] for item in blockers] == [unrelated.key, blocker.key]
    assert blockers[0] == {
        "key": unrelated.key,
        "status": unrelated.status,
        "full_read": f"oni show {unrelated.key} --json",
    }
    assert payload["activity"]["truncated"] is True
    assert len(payload["activity"]["items"]) == 2
    assert payload["source_evidence"] == {
        "assessment": {"state": "unknown", "reason": "blocked by unresolved dependency"},
        "source": None,
        "outcome": None,
        "target": None,
        "repository": None,
        "source_revision": None,
        "details": {"text": "", "truncated": False, "full_read": f"oni show {task.key} --json"},
    }
    assert "Newest arbitrary" not in json.dumps(payload)
    assert other_story.key not in json.dumps(payload)
    assert unrelated.body not in json.dumps(payload)

    conn = db.connect(config.db_path())
    try:
        after = {
            table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
            for table in ("item", "note", "link", "event")
        }
    finally:
        conn.close()
    assert after == before


def test_context_missing_key_is_a_structured_error(home, capsys) -> None:
    assert run("context", "NOPE-1", "--json") == 2
    assert json.loads(capsys.readouterr().out) == {
        "error": "no item with key 'NOPE-1'"
    }
    assert not config.db_path().exists()


def test_exceptions_and_rollup_are_scoped_bounded_and_read_only(home, capsys) -> None:
    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
        epic = items.create_item(conn, kind="epic", title="v1", parent_key=project.key)
        story = items.create_item(conn, kind="story", title="Work", parent_key=epic.key)
        for title in ("One", "Two"):
            task = items.create_item(conn, kind="task", title=title, parent_key=story.key)
            items.update_item(conn, task.key, expected_revision=task.revision, test_status="red")
        before = [tuple(row) for row in conn.execute("SELECT * FROM item ORDER BY id")]
    finally:
        conn.close()

    assert run("exceptions", project.key, "--limit", "1", "--json") == 0
    exceptions = json.loads(capsys.readouterr().out)
    assert exceptions["scope"] == {"key": project.key, "full_read": f"oni show {project.key} --json"}
    assert exceptions["stale_after_days"] == 7
    assert len(exceptions["exceptions"]["red_checks"]["items"]) == 1
    assert exceptions["exceptions"]["red_checks"]["truncated"] is True
    assert exceptions["exceptions"]["red_checks"]["items"][0]["full_read"].startswith("oni show AUTH-")

    assert run("rollup", project.key, "--json") == 0
    assert json.loads(capsys.readouterr().out)["tasks"]["total"] == 2

    conn = db.connect(config.db_path())
    try:
        assert [tuple(row) for row in conn.execute("SELECT * FROM item ORDER BY id")] == before
    finally:
        conn.close()


SESSIONS = "Sessions expire after 30 minutes."
TOKENS = "Tokens rotate daily."


def _auth_with_two_stories() -> None:
    """AUTH, epic AUTH-1, story AUTH-2 (SESSIONS) and story AUTH-3 (TOKENS)."""
    with closing(db.connect(config.db_path())) as conn:
        db.init_schema(conn)
        items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
        items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
        items.create_item(conn, kind="story", title="Sessions", parent_key="AUTH-1", body=SESSIONS)
        items.create_item(conn, kind="story", title="Tokens", parent_key="AUTH-1", body=TOKENS)


def test_exceptions_include_pending_memories(home, capsys) -> None:
    _auth_with_two_stories()
    with closing(db.connect(config.db_path())) as conn:
        old = memory.propose(conn, project="AUTH", kind="decision", title="Rotate tokens",
                             source_type="item", source="AUTH-3", excerpt=TOKENS,
                             at="2026-10-21T09:00:00")
        memory.accept(conn, old.slug, expected_revision=old.revision)
        items.update_item(conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision,
                          body="Tokens rotate weekly.")
        new = memory.propose(conn, project="AUTH", kind="decision", title="Expire sessions",
                             scope="AUTH-2", source_type="item", source="AUTH-2", excerpt=SESSIONS,
                             at="2026-10-21T10:00:00")

    assert run("exceptions", "AUTH", "--json") == 0
    page = json.loads(capsys.readouterr().out)["exceptions"]["pending_memories"]

    assert page["truncated"] is False
    proposed, stale = page["items"]
    assert (proposed["key"], proposed["state"], proposed["title"]) == (
        "AUTH-2", "proposed", "Expire sessions")
    assert proposed["note"]["slug"] == new.slug
    assert proposed["note"]["full_read"] == f"oni note show {new.slug} --json"
    assert proposed["full_read"] == "oni show AUTH-2 --json"
    assert proposed["memory_full_read"] == f"oni memory show {new.slug} --json"
    assert (stale["key"], stale["state"]) == ("AUTH", "stale")
    assert stale["memory_full_read"] == f"oni memory show {old.slug} --json"


def test_exceptions_and_brief_without_memory_table(home, capsys) -> None:
    _auth_with_two_stories()
    with closing(sqlite3.connect(config.db_path())) as raw:
        raw.execute("DROP TABLE memory")
        raw.commit()

    assert run("exceptions", "AUTH", "--json") == 0
    exceptions = json.loads(capsys.readouterr().out)["exceptions"]
    assert run("brief", "--json") == 0
    brief = json.loads(capsys.readouterr().out)["brief"]

    assert exceptions["pending_memories"] == {"items": [], "truncated": False}
    assert brief["pending_memories"] == 0


def test_context_activity_full_read_returns_exact_long_unicode_event_values(home, capsys) -> None:
    original = "初期 🥟\n" + "λ" * 1_100
    replacement = "更新 🚀\n" + "漢" * 1_100
    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        task = items.create_item(conn, kind="project", title="History", project_slug="HIST")
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, body=original)
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, body=replacement)
    finally:
        conn.close()

    assert run("context", task.key, "--json") == 0
    context = json.loads(capsys.readouterr().out)
    event = next(item for item in context["activity"]["items"] if item["field"] == "body")
    assert event["old"]["truncated"] is True
    assert event["new"]["truncated"] is True
    assert event["full_read"] == f"oni history {task.key} --json"

    assert run("history", task.key, "--json") == 0
    history = json.loads(capsys.readouterr().out)
    body_event = next(item for item in history if item["id"] == event["id"])
    assert body_event["old"] == original
    assert body_event["new"] == replacement


def test_history_missing_key_is_a_structured_error(home, capsys) -> None:
    assert run("history", "NOPE-1", "--json") == 2
    assert json.loads(capsys.readouterr().out) == {
        "error": "no item with key 'NOPE-1'"
    }
    assert not config.db_path().exists()


@pytest.mark.parametrize("limit", ["0", "201"])
def test_context_rejects_limits_outside_its_bound(home, capsys, limit) -> None:
    assert run("context", "NOPE-1", "--limit", limit, "--json") == 2
    assert json.loads(capsys.readouterr().out) == {
        "error": "argument --limit: context limit must be an integer from 1 to 200"
    }


def test_json_empty_next_is_null_with_not_found_exit_code(home, capsys) -> None:
    assert run("next", "--json") == 1
    assert json.loads(capsys.readouterr().out) is None


def test_json_unknown_key_is_a_structured_not_found_error(home, capsys) -> None:
    assert run("show", "NOPE-1", "--json") == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"error": "no item with key 'NOPE-1'"}


def test_json_invalid_argument_is_a_structured_user_error(home, capsys) -> None:
    assert run("ls", "--kind", "not-a-kind", "--json") == 2
    payload = json.loads(capsys.readouterr().out)
    assert "invalid choice" in payload["error"]


def test_search(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Authentication", "--slug", "AUTH")
    capsys.readouterr()
    run("search", "authentication", "--json")
    assert json.loads(capsys.readouterr().out)[0]["ident"] == "AUTH"


def _seed_two_projects(capsys) -> dict[str, str]:
    """AUTH and BILL, each with an epic and a story whose titles say 'session'."""
    out: dict[str, str] = {}
    for slug in ("AUTH", "BILL"):
        run("add", "--kind", "project", "--title", f"{slug} app", "--slug", slug)
        run("add", "--kind", "epic", "--parent", slug, "--title", "session v1")
        run("add", "--kind", "story", "--parent", f"{slug}-1", "--title", "session")
        out[slug] = f"{slug}-2"
    capsys.readouterr()
    return out


def test_search_project_and_kind_flags(home, capsys) -> None:
    keys = _seed_two_projects(capsys)
    assert run("search", "session", "--json", "--project", "AUTH", "--kind", "story") == 0
    assert [h["ident"] for h in json.loads(capsys.readouterr().out)] == [keys["AUTH"]]


def test_search_kind_accepts_a_comma_list(home, capsys) -> None:
    _seed_two_projects(capsys)
    assert run("search", "session", "--json", "--kind", "epic,story") == 0
    found = {h["ident"] for h in json.loads(capsys.readouterr().out)}
    assert found == {"AUTH-1", "AUTH-2", "BILL-1", "BILL-2"}


def test_search_unknown_kind_is_a_parse_error(home, capsys) -> None:
    assert run("search", "session", "--json", "--kind", "epic,bogus") == 2
    assert "unknown kind" in json.loads(capsys.readouterr().out)["error"]


def test_search_unknown_project_is_a_structured_error(home, capsys) -> None:
    _seed_two_projects(capsys)
    assert run("search", "session", "--json", "--project", "NOPE") == 2
    assert "no project" in json.loads(capsys.readouterr().out)["error"]


def test_search_empty_project_is_rejected_not_ignored(home, capsys) -> None:
    _seed_two_projects(capsys)
    assert run("--json", "search", "session", "--project", "") == 2
    assert "no project" in json.loads(capsys.readouterr().out)["error"]


def test_search_non_project_key_is_rejected(home, capsys) -> None:
    _seed_two_projects(capsys)
    assert run("search", "session", "--json", "--project", "AUTH-1") == 2
    assert "not a project" in json.loads(capsys.readouterr().out)["error"]
    assert run("search", "session", "--json", "--project", "AU") == 2
    assert "no project" in json.loads(capsys.readouterr().out)["error"]


def test_search_plain_text_with_punctuation_succeeds(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Post login", "--slug", "AUTH")
    capsys.readouterr()
    assert run("search", 'post-login: "x"', "--json") == 0
    assert [h["ident"] for h in json.loads(capsys.readouterr().out)] == ["AUTH"]


def test_search_with_no_searchable_words_says_so(home, capsys) -> None:
    assert run("search", "!!!") == 0
    assert capsys.readouterr().out.strip() == "No searchable words in query."
    assert run("search", "!!!", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_search_raw_invalid_query_is_structured_error(home, capsys) -> None:
    assert run("--json", "search", "--raw", "NEAR(") == 2
    assert json.loads(capsys.readouterr().out)["error"].startswith("invalid FTS query")


def test_search_raw_passes_fts_syntax_through(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Authentication", "--slug", "AUTH")
    capsys.readouterr()
    assert run("search", "--raw", "auth*", "--json") == 0
    assert [h["ident"] for h in json.loads(capsys.readouterr().out)] == ["AUTH"]


def test_note_and_goal_and_link(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("note", "new", "--title", "Design", "--body", "notes here")
    run("goal", "new", "--title", "Ship v1")
    assert run("link", "AUTH", "advances", "ship-v1") == 0
    capsys.readouterr()
    run("links", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)[0]["predicate"] == "advances"


def test_goal_new_round_trips_accountability_and_cadence(home, capsys) -> None:
    assert run(
        "goal", "new", "--title", "Ship v1", "--measure", "releases",
        "--target", "1", "--accountability", "Friday review",
        "--checkin-cadence", "weekly", "--json", "--actor", "agent:test",
    ) == 0
    goal = json.loads(capsys.readouterr().out)
    assert {
        key: goal[key]
        for key in ("slug", "title", "measure", "target", "status",
                    "accountability", "checkin_cadence")
    } == {
        "slug": "ship-v1", "title": "Ship v1", "measure": "releases",
        "target": "1", "status": "active", "accountability": "Friday review",
        "checkin_cadence": "weekly",
    }

    conn = db.connect(config.db_path())
    try:
        row = conn.execute(
            "SELECT field, goal_slug, actor FROM event WHERE goal_slug = ?",
            (goal["slug"],),
        ).fetchone()
        assert tuple(row) == ("created", goal["slug"], "agent:test")
    finally:
        conn.close()


def test_goal_set_clears_nullable_fields_and_records_goal_events(home, capsys) -> None:
    run(
        "goal", "new", "--title", "Ship v1", "--accountability", "Friday review",
        "--checkin-cadence", "weekly", "--actor", "agent:test",
    )
    capsys.readouterr()
    assert run(
        "goal", "set", "ship-v1", "--status", "met", "--accountability", "",
        "--checkin-cadence", "   ", "--json", "--actor", "agent:test",
    ) == 0
    goal = json.loads(capsys.readouterr().out)
    assert goal["status"] == "met"
    assert goal["accountability"] is None
    assert goal["checkin_cadence"] is None

    conn = db.connect(config.db_path())
    try:
        rows = conn.execute(
            "SELECT field, old, new, goal_slug, actor FROM event "
            "WHERE goal_slug = ? AND field IN ('accountability', 'checkin_cadence') "
            "ORDER BY id",
            (goal["slug"],),
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            ("accountability", "Friday review", None, "ship-v1", "agent:test"),
            ("checkin_cadence", "weekly", None, "ship-v1", "agent:test"),
        ]
    finally:
        conn.close()


def test_goal_set_unknown_slug_exits_2(home, capsys) -> None:
    assert run("goal", "set", "missing", "--status", "met") == 2
    assert "missing" in capsys.readouterr().err


def test_goal_set_invalid_status_exits_2_without_mutation(home, capsys) -> None:
    run("goal", "new", "--title", "Ship v1", "--actor", "agent:test")
    capsys.readouterr()
    conn = db.connect(config.db_path())
    try:
        before = conn.execute("SELECT count(*) FROM event").fetchone()[0]
    finally:
        conn.close()

    assert run("goal", "set", "ship-v1", "--status", "nope") == 2
    assert "invalid choice" in capsys.readouterr().err

    conn = db.connect(config.db_path())
    try:
        assert conn.execute("SELECT status FROM goal WHERE slug = 'ship-v1'").fetchone()[0] == "active"
        assert conn.execute("SELECT count(*) FROM event").fetchone()[0] == before
    finally:
        conn.close()


def test_link_bad_predicate_exits_2(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("goal", "new", "--title", "Ship v1")
    assert run("link", "AUTH", "refs", "ship-v1") == 2


def test_typed_link_and_links_keep_colliding_records_separate(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("note", "new", "--title", "Shared")
    run("goal", "new", "--title", "Shared")
    capsys.readouterr()

    assert run("link", "item:AUTH", "advances", "goal:shared") == 0
    assert run("link", "note:shared", "documents", "item:AUTH") == 0
    capsys.readouterr()

    assert run("links", "goal:shared", "--json") == 0
    assert [row["predicate"] for row in json.loads(capsys.readouterr().out)] == [
        "advances"
    ]
    assert run("links", "note:shared", "--json") == 0
    assert [row["predicate"] for row in json.loads(capsys.readouterr().out)] == [
        "documents"
    ]


def test_bare_ambiguous_link_ref_exits_2_without_mutation(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("note", "new", "--title", "Shared")
    run("goal", "new", "--title", "Shared")
    capsys.readouterr()

    assert run("link", "AUTH", "advances", "shared") == 2
    err = capsys.readouterr().err
    assert "ambiguous" in err
    assert "note:shared" in err and "goal:shared" in err

    conn = db.connect(config.db_path())
    try:
        assert conn.execute("SELECT COUNT(*) FROM link").fetchone()[0] == 0
    finally:
        conn.close()


def test_add_task_without_a_parent_fails_before_creating_a_row(home, capsys) -> None:
    assert run("add", "--kind", "task", "--title", "Loose") == 2
    assert "task requires a story parent; pass --parent" in capsys.readouterr().err
    conn = db.connect(config.db_path())
    try:
        assert conn.execute("SELECT COUNT(*) FROM item").fetchone()[0] == 0
    finally:
        conn.close()


def test_help_does_not_list_triage(home, capsys) -> None:
    assert run("--help") == 0
    assert "triage" not in capsys.readouterr().out


def test_help_does_not_list_removed_voice_capture_command(home, capsys) -> None:
    assert run("--help") == 0
    assert "capture" not in capsys.readouterr().out


def test_mv_reparents(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "epic", "--title", "v2", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    assert run("mv", "AUTH-3", "--parent", "AUTH-2") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["path"] == "AUTH/AUTH-2/AUTH-3"


def test_tree_output_is_indented(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    capsys.readouterr()
    run("tree", "AUTH")
    assert "  AUTH-1" in capsys.readouterr().out


def test_no_command_exits_2(home) -> None:
    assert run() == 2


def test_repo_add_and_ls(home, capsys, tmp_path) -> None:
    d = tmp_path / "proj"
    d.mkdir()
    assert run("repo", "add", str(d)) == 0
    capsys.readouterr()
    assert run("--json", "repo", "ls") == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 1 and out[0]["path"] == str(d.resolve())


def test_repo_add_missing_path_exits_2(home, capsys, tmp_path) -> None:
    assert run("repo", "add", str(tmp_path / "gone")) == 2
    assert "not a directory" in capsys.readouterr().err


# Only `collect` is exercised in this file; `test` merely has to be well-formed,
# which now means carrying a {report} slot.
CONFIG_OK = """\
[commands]
test    = "%(py)s -c pass {report} {target}"
collect = "%(py)s -c pass {target}"
"""

CONFIG_COLLECT_FAILS = """\
[commands]
test    = "%(py)s -c pass {report} {target}"
collect = "%(py)s -c 'import sys; sys.exit(4)' {target}"
"""


@pytest.fixture
def managed(tmp_path):
    import shlex
    import sys
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")

    def configure(template: str) -> None:
        (d / ".onigiri.toml").write_text(
            template % {"py": shlex.quote(sys.executable)}, encoding="utf-8"
        )

    configure(CONFIG_OK)
    return d, configure


def _task_parent() -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")


def test_add_with_a_chained_target_exits_2_and_creates_nothing(home, capsys, managed):
    d, _ = managed
    run("repo", "add", str(d))
    _task_parent()
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--repo", str(d), "--test", "tests/test_auth.py::t; rm -rf /") == 2
    assert "shell metacharacter" in capsys.readouterr().err
    assert run("ls", "--kind", "task", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_add_with_a_good_target_passes_collect(home, capsys, managed):
    d, _ = managed
    run("repo", "add", str(d))
    _task_parent()
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--repo", str(d), "--test", "tests/test_auth.py::test_login") == 0


def test_add_fails_synchronously_when_collect_rejects_the_target(home, capsys, managed):
    d, configure = managed
    run("repo", "add", str(d))
    _task_parent()
    configure(CONFIG_COLLECT_FAILS)
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--repo", str(d), "--test", "tests/test_typo.py::test_lgoin") == 2
    assert "collect found no test" in capsys.readouterr().err


def test_add_warns_when_the_repo_has_no_collect_command(home, capsys, managed):
    d, configure = managed
    run("repo", "add", str(d))
    _task_parent()
    configure('[commands]\ntest = "true {report} {target}"\n')
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--repo", str(d), "--test", "tests/test_auth.py::test_login") == 0
    assert "no [commands].collect" in capsys.readouterr().err


def test_add_with_a_missing_config_exits_2_naming_the_file(home, capsys, tmp_path):
    d = tmp_path / "bare"
    d.mkdir()
    run("repo", "add", str(d))
    _task_parent()
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--repo", str(d), "--test", "tests/test_x.py::test_y") == 2
    assert ".onigiri.toml" in capsys.readouterr().err


# The ordinary shape: the repo is attached at the project, the target lives on a
# task three levels down, and nobody retypes --repo on every `add`.
def _chain(d) -> None:
    """AUTH (attached to the repo) → AUTH-1 epic → AUTH-2 story."""
    run("repo", "add", str(d))
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH", "--repo", str(d))
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")


def test_add_checks_containment_through_the_parent(home, capsys, managed, tmp_path):
    d, _ = managed
    (tmp_path / "outside").mkdir()
    # A symlink, not '..': the '..' check runs without a repo, so only a target
    # that resolves out can prove the containment half actually ran.
    (d / "escape").symlink_to(tmp_path / "outside")
    _chain(d)
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--test", "escape/test_x.py::t") == 2
    assert "outside the repo" in capsys.readouterr().err
    assert run("ls", "--kind", "task", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_add_runs_collect_through_the_parent(home, capsys, managed):
    d, configure = managed
    configure(CONFIG_COLLECT_FAILS)
    _chain(d)
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--test", "tests/test_typo.py::test_lgoin") == 2
    assert "collect found no test" in capsys.readouterr().err


def test_add_through_the_parent_leaves_the_task_unattached(home, capsys, managed):
    d, _ = managed
    _chain(d)
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--test", "tests/test_auth.py::test_login") == 0
    assert "containment unchecked" not in capsys.readouterr().err
    run("show", "AUTH-3", "--json")
    # Inheriting a repo for validation must not attach one: repos live at the
    # project, and `repo_for_item` walks up to find them.
    assert json.loads(capsys.readouterr().out)["repo_id"] is None


def test_add_still_warns_when_no_ancestor_has_a_repo(home, capsys, managed):
    d, _ = managed
    run("repo", "add", str(d))
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--test", "tests/test_auth.py::test_login") == 0
    assert "containment unchecked" in capsys.readouterr().err


def test_add_with_an_unknown_repo_still_exits_2(home, capsys, managed):
    d, _ = managed
    _chain(d)
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2",
               "--repo", "no-such-repo", "--test", "tests/test_auth.py::test_login") == 2
    assert "no repo matching" in capsys.readouterr().err


def test_set_checks_containment_through_the_item(home, capsys, managed, tmp_path):
    d, _ = managed
    (tmp_path / "outside").mkdir()
    (d / "escape").symlink_to(tmp_path / "outside")
    _chain(d)
    run("add", "--kind", "task", "--title", "X", "--parent", "AUTH-2")
    capsys.readouterr()
    assert run("set", "AUTH-3", "--test-target", "escape/test_x.py::t") == 2
    assert "outside the repo" in capsys.readouterr().err


def _make_task(home) -> str:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    run("add", "--kind", "task", "--title", "Log in", "--parent", "AUTH-2")
    return "AUTH-3"


def test_set_done_is_refused_for_an_untested_task(home, capsys) -> None:
    key = _make_task(home)
    capsys.readouterr()
    assert run("set", key, "--status", "done") == 2
    assert "oni test" in capsys.readouterr().err


def test_force_without_reason_is_refused(home, capsys) -> None:
    key = _make_task(home)
    capsys.readouterr()
    assert run("set", key, "--status", "done", "--force") == 2
    assert "--reason" in capsys.readouterr().err


def test_force_with_reason_closes_the_task(home, capsys) -> None:
    key = _make_task(home)
    capsys.readouterr()
    assert run("set", key, "--status", "done", "--force",
               "--reason", "verified by hand") == 0
    capsys.readouterr()
    run("show", key, "--json")
    assert json.loads(capsys.readouterr().out)["status"] == "done"


def test_sync_ci_without_gh_exits_2(home, capsys, tmp_path, monkeypatch) -> None:
    from onigiri import ci

    def boom(*a, **k):
        raise FileNotFoundError(2, "No such file or directory", "gh")

    d = tmp_path / "auth"
    d.mkdir()
    run("repo", "add", str(d))
    monkeypatch.setattr(ci.subprocess, "run", boom)
    capsys.readouterr()
    assert run("sync-ci", str(d)) == 2
    assert "gh" in capsys.readouterr().err


def test_sync_ci_on_an_unknown_repo_exits_2(home, capsys) -> None:
    assert run("sync-ci", "not-a-repo") == 2


def test_brief_prints_without_persisting(capsys, home) -> None:
    assert run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH") == 0
    capsys.readouterr()
    assert run("brief", "--date", "2026-08-04") == 0
    out = capsys.readouterr().out
    assert "Brief 2026-08-04" in out

    conn = db.connect(config.db_path())
    try:
        rows = conn.execute("SELECT kind, title FROM note").fetchall()
    finally:
        conn.close()
    assert rows == []


def test_brief_json_carries_every_section(capsys, home) -> None:
    assert run("brief", "--date", "2026-08-04", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["brief"]["date"] == "2026-08-04"
    assert payload["brief"]["due"] == []
    assert payload["note"] is None
    assert payload["push"] is None


def test_empty_brief_does_not_create_a_store(capsys, home) -> None:
    assert not config.db_path().exists()
    assert run("brief", "--date", "2026-08-04") == 0
    capsys.readouterr()
    assert not config.db_path().exists()


@pytest.mark.parametrize(
    ("command", "heading"), [("brief", "Brief"), ("digest", "Digest")]
)
def test_summaries_read_a_read_only_store_without_changing_it(
    capsys, home, command, heading
) -> None:
    assert run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH") == 0
    capsys.readouterr()
    path = config.db_path()
    conn = db.connect(path)
    try:
        before = {
            "items": [
                tuple(row) for row in conn.execute(
                    "SELECT key, created_at, updated_at FROM item ORDER BY id"
                )
            ],
            "notes": [
                tuple(row) for row in conn.execute(
                    "SELECT slug, created_at, updated_at FROM note ORDER BY id"
                )
            ],
            "events": [
                tuple(row) for row in conn.execute(
                    "SELECT id, ts FROM event ORDER BY id"
                )
            ],
        }
    finally:
        conn.close()
    path.chmod(0o444)
    try:
        assert run(command, "--date", "2026-08-04") == 0
    finally:
        path.chmod(0o644)
    assert f"{heading} 2026-08-04" in capsys.readouterr().out
    conn = db.connect(path)
    try:
        after = {
            "items": [
                tuple(row) for row in conn.execute(
                    "SELECT key, created_at, updated_at FROM item ORDER BY id"
                )
            ],
            "notes": [
                tuple(row) for row in conn.execute(
                    "SELECT slug, created_at, updated_at FROM note ORDER BY id"
                )
            ],
            "events": [
                tuple(row) for row in conn.execute(
                    "SELECT id, ts FROM event ORDER BY id"
                )
            ],
        }
    finally:
        conn.close()
    assert after == before


def test_brief_reads_a_delete_journal_store_read_only(capsys, home) -> None:
    assert run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH") == 0
    capsys.readouterr()
    path = config.db_path()
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA journal_mode = DELETE").fetchone()[0].lower() == "delete"
    finally:
        conn.close()

    assert run("brief", "--date", "2026-08-04") == 0
    assert "Brief 2026-08-04" in capsys.readouterr().out


def test_brief_publish_creates_one_attributed_note_event(capsys, home) -> None:
    assert run(
        "brief", "--date", "2026-08-04", "--publish", "--actor", "agent:test", "--json"
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["note"]["kind"] == "brief"
    assert payload["push"] is None

    conn = db.connect(config.db_path())
    try:
        rows = conn.execute(
            "SELECT field, new, actor FROM event WHERE note_slug = ?",
            (payload["note"]["slug"],),
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(row) for row in rows] == [("created", "brief", "agent:test")]


def test_brief_push_requires_explicit_publish(capsys, home) -> None:
    assert run("brief", "--date", "2026-08-04", "--push") == 2
    assert "--push needs --publish" in capsys.readouterr().err


def test_brief_rejects_a_bad_date(capsys, home) -> None:
    assert run("brief", "--date", "not-a-date") == 2
    assert "error:" in capsys.readouterr().err


def test_export_md_writes_the_projection(capsys, home, tmp_path) -> None:
    target = tmp_path / "vault"
    assert run("export", "--md", str(target)) == 0
    assert (target / "index.md").exists()
    assert str(target / "index.md") in capsys.readouterr().out


def test_export_commit_without_md_is_a_user_error(capsys, home) -> None:
    assert run("export", "--commit") == 2
    assert "--commit needs --md" in capsys.readouterr().err


def test_export_md_into_a_managed_repo_exits_two(capsys, home, tmp_path) -> None:
    code = tmp_path / "code"
    code.mkdir()
    assert run("repo", "add", str(code)) == 0
    assert run("export", "--md", str(code)) == 2
    assert "managed repo" in capsys.readouterr().err


def test_export_commit_on_the_default_dir_initializes_git_and_commits(
    capsys, home
) -> None:
    # The default dir is Onigiri's own; nothing else could have set up a repo
    # there, so `--commit` may `git init` it rather than erroring.
    assert run("export", "--md", "--commit") == 0
    err = capsys.readouterr().err
    assert (home / "export" / ".git").is_dir()
    assert "nothing to commit" not in err  # a real commit happened
def test_export_commit_on_a_user_supplied_dir_still_errors(
    capsys, home, tmp_path
) -> None:
    # A user-supplied DIR is theirs; Onigiri must not silently init it.
    target = tmp_path / "vault"
    assert run("export", "--md", str(target), "--commit") == 2
    assert "not a git repository" in capsys.readouterr().err
    assert not (target / ".git").exists()


def test_brief_survives_a_push_with_no_topic_configured(capsys, home) -> None:
    # No config.toml exists, so there is no topic: the push fails and the
    # brief is still in the database.
    assert run("brief", "--date", "2026-08-04", "--publish", "--push", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["push"]["ok"] is False
    assert "topic" in payload["push"]["error"]

    conn = db.connect(config.db_path())
    try:
        row = conn.execute("SELECT body FROM note").fetchone()
    finally:
        conn.close()
    assert row is not None and "Brief 2026-08-04" in row["body"]


def test_brief_push_failure_warns_on_stderr_and_still_exits_0(capsys, home) -> None:
    # The digest surfaces this failure by spec (§14) — that's for the
    # unattended job. An interactive `oni brief --publish --push` should not make the
    # user wait until evening to learn their push is broken.
    assert run("brief", "--date", "2026-08-04", "--publish", "--push") == 0
    err = capsys.readouterr().err
    assert "warning: push failed:" in err
    assert "topic" in err


def test_brief_push_failure_is_silent_in_json_mode(capsys, home) -> None:
    # The payload already carries push.ok / push.error; --json is for a
    # machine reader, not a place to also print a human warning.
    assert run("brief", "--date", "2026-08-04", "--publish", "--push", "--json") == 0
    assert "warning:" not in capsys.readouterr().err


def test_digest_prints_without_persisting(capsys, home) -> None:
    assert not config.db_path().exists()
    assert run("digest", "--date", "2026-08-04") == 0
    assert "Digest 2026-08-04" in capsys.readouterr().out
    assert not config.db_path().exists()


def test_digest_json_carries_the_note_and_no_push(capsys, home) -> None:
    assert run("digest", "--date", "2026-08-04", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["digest"]["date"] == "2026-08-04"
    assert payload["note"] is None
    assert payload["push"] is None


def test_digest_rejects_a_malformed_date(capsys, home) -> None:
    assert run("digest", "--date", "the-4th") == 2
    assert "the-4th" in capsys.readouterr().err
def test_export_ics_writes_the_file(
    capsys: pytest.CaptureFixture[str], home, tmp_path
) -> None:
    target = tmp_path / "out.ics"
    assert cli.main(["export", "--ics", str(target)]) == 0
    assert target.read_text(encoding="utf-8").startswith("BEGIN:VCALENDAR")
    assert str(target) in capsys.readouterr().out


def test_export_ics_with_no_path_uses_onigiri_home(
    capsys: pytest.CaptureFixture[str], home
) -> None:
    assert cli.main(["export", "--ics"]) == 0
    assert (home / "calendar.ics").exists()


def test_export_with_no_flag_is_a_user_error(
    capsys: pytest.CaptureFixture[str], home
) -> None:
    assert cli.main(["export"]) == 2
    assert "nothing to export" in capsys.readouterr().err
def test_install_agents_prints_without_writing(
    capsys: pytest.CaptureFixture[str], home, tmp_path
) -> None:
    target = tmp_path / "LaunchAgents"
    assert run("install-agents", "--target-dir", str(target)) == 0
    out = capsys.readouterr().out
    assert "local.onigiri.morning-brief" in out
    assert not target.exists()


def test_install_agents_writes_behind_the_flag(
    capsys: pytest.CaptureFixture[str], home, tmp_path
) -> None:
    target = tmp_path / "LaunchAgents"
    assert run("install-agents", "--write",
               "--target-dir", str(target), "--log-dir", str(tmp_path / "logs")) == 0
    written = sorted(p.name for p in target.glob("*.plist"))
    assert len(written) == 4
    assert "launchctl bootstrap" in capsys.readouterr().err


def test_install_agents_catches_file_not_found_error(
    capsys: pytest.CaptureFixture[str], home, tmp_path, monkeypatch
) -> None:
    from onigiri import agents

    def boom() -> None:
        raise FileNotFoundError("cannot find the `oni` executable")

    monkeypatch.setattr(agents, "oni_path", boom)
    target = tmp_path / "LaunchAgents"
    assert run("install-agents", "--target-dir", str(target)) == 2
    assert "cannot find the `oni` executable" in capsys.readouterr().err


def test_d_stringifies_paths_inside_dataclasses() -> None:
    import dataclasses as dc
    import pathlib

    @dc.dataclass(frozen=True)
    class Holder:
        where: pathlib.Path

    assert cli._d(Holder(pathlib.Path("/tmp/x"))) == {"where": "/tmp/x"}


def test_label_attach_single(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()
    assert run("label", "AUTH", "+bug") == 0
    out = capsys.readouterr().out
    assert "bug" in out


def test_label_attach_multiple(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()
    assert run("label", "AUTH", "+bug", "+wip") == 0
    capsys.readouterr()
    run("--json", "label", "AUTH")
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 2
    assert {lb["name"] for lb in out} == {"bug", "wip"}


def test_label_detach_single(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("label", "AUTH", "+bug", "+wip")
    capsys.readouterr()
    assert run("label", "AUTH", "-wip") == 0
    out = capsys.readouterr().out
    assert "bug" in out
    assert "wip" not in out


def test_label_mixed_attach_and_detach(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("label", "AUTH", "+bug", "+wip")
    capsys.readouterr()
    assert run("label", "AUTH", "+hotfix", "-wip") == 0
    capsys.readouterr()
    run("--json", "label", "AUTH")
    out = json.loads(capsys.readouterr().out)
    assert {lb["name"] for lb in out} == {"bug", "hotfix"}


def test_label_invalid_token_without_prefix_exits_2(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()
    assert run("label", "AUTH", "invalid") == 2
    assert "must start with + or -" in capsys.readouterr().err


def test_label_global_flag_after_subcommand_exits_2(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()
    assert run("label", "AUTH", "+bug", "--json") == 2
    assert "put global flags before the subcommand" in capsys.readouterr().err


def test_label_json_output(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()
    assert run("--json", "label", "AUTH", "+bug", "+wip") == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 2
    assert all("name" in lb for lb in out)


def test_typed_label_targets_a_note_and_bare_ambiguity_does_not_mutate(
    home: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run("note", "new", "--title", "Shared")
    run("goal", "new", "--title", "Shared")
    capsys.readouterr()

    assert run("label", "note:shared", "+decision") == 0
    capsys.readouterr()
    assert run("label", "shared", "+wrong") == 2
    err = capsys.readouterr().err
    assert "ambiguous" in err
    assert "note:shared" in err and "goal:shared" in err

    conn = db.connect(config.db_path())
    try:
        names = conn.execute(
            "SELECT l.name FROM label l JOIN note_label nl ON nl.label_id = l.id"
            " JOIN note n ON n.id = nl.note_id WHERE n.slug = 'shared'"
        ).fetchall()
        assert [row["name"] for row in names] == ["decision"]
        assert conn.execute("SELECT COUNT(*) FROM label").fetchone()[0] == 1
    finally:
        conn.close()


def test_typed_goal_label_ref_is_rejected(home, capsys) -> None:
    run("goal", "new", "--title", "Shared")
    capsys.readouterr()
    assert run("label", "goal:shared", "+wrong") == 2
    assert "only items and notes take labels" in capsys.readouterr().err


def test_ls_filters_by_label(home: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    run("label", "AUTH-2", "+bug")
    capsys.readouterr()
    assert run("ls", "--json", "--label", "bug") == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 1
    assert out[0]["key"] == "AUTH-2"


def test_abbreviated_actor_flag_is_rejected_not_misattributed(home, capsys) -> None:
    # M1: argparse abbreviation matching used to let `--act` stand in for
    # `--actor`, but the raw-token actor scan only recognizes the full
    # `--actor`/`--actor=` spelling, so the actor silently reset to "human"
    # instead of failing loudly. `allow_abbrev=False` makes argparse reject
    # the abbreviation outright.
    exit_code = run(
        "add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--act", "agent:claude",
    )
    assert exit_code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_old_schema_store_reports_json_error_on_read_only_command(home, capsys) -> None:
    # M5: a read-only command against an older-schema store must surface the
    # existing JSON error contract, not an uncaught RuntimeError traceback.
    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    finally:
        conn.close()

    assert run("brief", "--json") == 2

    result = json.loads(capsys.readouterr().out)
    assert "needs migration" in result["error"]


def test_json_flag_is_honored_when_a_search_value_is_literally_label(
    home: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for argv in (("search", "label", "--json"), ("--json", "search", "label"),
                 ("--actor", "agent:t", "--json", "search", "label")):
        capsys.readouterr()
        assert run(*argv) == 0
        assert isinstance(json.loads(capsys.readouterr().out), list)


def test_json_flag_after_a_real_label_command_is_still_a_label_token(
    home: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    capsys.readouterr()
    assert run("--actor", "agent:t", "--json", "label", "AUTH", "+bug") == 0
    assert json.loads(capsys.readouterr().out)
    assert run("label", "AUTH", "+bug", "--json") == 2


def test_sync_ci_reports_rejections_as_json_and_exits_1(
    home: pathlib.Path, capsys: pytest.CaptureFixture[str], tmp_path, monkeypatch
) -> None:
    from onigiri import ci

    d = tmp_path / "auth"
    d.mkdir()
    run("repo", "add", str(d))
    monkeypatch.setattr(
        ci, "sync",
        lambda *a, **k: ci.SyncResult(
            updated=[("AUTH-3", "green")], rejected=[("AUTH-4", "claimed by agent:a")]
        ),
    )
    capsys.readouterr()
    assert run("sync-ci", str(d), "--json") == 1
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "updated": [{"key": "AUTH-3", "test_status": "green"}],
        "rejected": [{"key": "AUTH-4", "error": "claimed by agent:a"}],
    }


def _leaf_parsers(
    parser: argparse.ArgumentParser, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], argparse.ArgumentParser]]:
    nested = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not nested:
        yield path, parser
    for action in nested:
        for name, child in action.choices.items():
            yield from _leaf_parsers(child, (*path, name))


def test_every_subcommand_has_a_handler() -> None:
    leaves = dict(_leaf_parsers(cli._build_parser()))
    # Guard against a walker that finds nothing and so passes vacuously.
    assert {("doctor",), ("brief",), ("memory", "ls"), ("eval", "run"), ("repo", "add")} <= leaves.keys()
    missing = [" ".join(path) for path, leaf in leaves.items() if not callable(leaf.get_default("func"))]
    assert missing == []
    # main calls the store-free commands (doctor, backup, eval, orient) as
    # func(args) and every other command as func(args, conn).
    wrong_arity = [
        " ".join(path)
        for path, leaf in leaves.items()
        if len(inspect.signature(leaf.get_default("func")).parameters)
        != (1 if path[0] in ("doctor", "backup", "eval", "orient") else 2)
    ]
    assert wrong_arity == []


def test_store_routing_unchanged(home: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Commands main routes before the store opens never create it.
    assert cli.main(["doctor", "--json"]) == 0
    assert cli.main(["eval", "candidates"]) == 0
    assert cli.main(["backup", str(home / "copy.db")]) == 2  # no store to copy
    assert cli.main(["orient", "--cwd", str(home)]) == 0
    assert not (home / "onigiri.db").exists()

    # Read-only commands open an existing store read-only; `ls` is the
    # read-write control. (brief/digest without --publish and a missing-key
    # context/history on an absent store are also pinned by the tests above.)
    assert cli.main(["add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"]) == 0
    opened: list[tuple[str, bool]] = []
    real_connect = db.connect

    def spy(path: object, **kwargs: bool) -> sqlite3.Connection:
        opened.append((str(path), kwargs.get("read_only", False)))
        return real_connect(path, **kwargs)

    monkeypatch.setattr(db, "connect", spy)
    store = str(config.db_path())
    for argv, read_only in [
        (["context", "AUTH"], True),
        (["history", "AUTH"], True),
        (["exceptions", "AUTH"], True),
        (["rollup", "AUTH"], True),
        (["brief"], True),
        (["digest"], True),
        (["brief", "--publish"], False),
        (["ls"], False),
    ]:
        opened.clear()
        assert cli.main(argv) == 0, argv
        assert opened == [(store, read_only)], argv


@pytest.mark.parametrize(
    "code", ["import onigiri.cli", "import onigiri.evaluation; import onigiri.cli"]
)
def test_cli_imports_cleanly_in_any_order(tmp_path: pathlib.Path, code: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True,
        env={**os.environ, "ONIGIRI_HOME": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
