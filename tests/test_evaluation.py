import hashlib
import os
import re
import sqlite3
import tomllib
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from eval_helpers import freeze, oni, seed

from onigiri import cli, config, db, evaluation, evaluation_report, items, recall
from onigiri.evaluation import (
    METHODS,
    Answer,
    Candidate,
    Question,
    Row,
    Run,
    Score,
    answer,
    candidates,
    check_labels,
    load_questions,
    render_report,
    run,
    run_cli,
    score,
    snapshot_home,
    write_report,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "docs/eval/questions.example.toml"

VALID = 'id = "q1"\nproject = "AUTH"\ntext = "why?"\nexpect = ["AUTH-1"]\n'


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "questions.toml"
    path.write_text(body, encoding="utf-8")
    return path


def _table(**replace: str | None) -> str:
    """The VALID table with some lines replaced, or dropped when None."""
    lines = {line.split(" =")[0]: line for line in VALID.splitlines()}
    for key, line in replace.items():
        if line is None:
            lines.pop(key)
        else:
            lines[key] = line
    return "[[question]]\n" + "\n".join(lines.values()) + "\n"


def test_load_questions_parses_all_fields(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        '[[question]]\nid = "q1"\nproject = "AUTH"\ntext = "why sessions?"\n'
        'expect = ["AUTH-2", "session-notes"]\nlatest = "AUTH-9"\n'
        'decision = "use-jwt"\nsource = "ONI-3 notes, 2026-10-01"\n\n'
        "[[question]]\n" + VALID.replace('"q1"', '"q2"'),
    )
    full, bare = load_questions(path)
    assert full == Question(
        id="q1",
        project="AUTH",
        text="why sessions?",
        expect=("AUTH-2", "session-notes"),
        latest="AUTH-9",
        decision="use-jwt",
        source="ONI-3 notes, 2026-10-01",
    )
    assert bare == Question(
        id="q2", project="AUTH", text="why?", expect=("AUTH-1",),
        latest=None, decision=None, source=None,
    )
    assert isinstance(bare.expect, tuple)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("# nothing here\n", "PATH: no \\[\\[question\\]\\] tables"),
        ("[question]\n" + VALID, "PATH: no \\[\\[question\\]\\] tables"),  # one table, not a list
        ("question = []\n", "PATH: no \\[\\[question\\]\\] tables"),
        ('question = [{ id = "q1" }, 5]\n', "PATH: no \\[\\[question\\]\\] tables"),
        (
            _table(id="id = 5"),
            "question '\\?': id must be a non-blank string",
        ),
        (
            _table(text=None) + 'expected = ["AUTH-1"]\n',  # two problems: the unknown key is first
            "question 'q1': unknown key 'expected'",
        ),
        (
            _table(id=None),
            "question '\\?': id must be a non-blank string",
        ),
        (
            _table(id='id = "  "'),
            "question '  ': id must be a non-blank string",
        ),
        (
            _table(project=None),
            "question 'q1': project must be a non-blank string",
        ),
        (
            _table(project='project = ""'),
            "question 'q1': project must be a non-blank string",
        ),
        (
            _table(text=None),
            "question 'q1': text must be a non-blank string",
        ),
        (
            _table(text='text = " "'),
            "question 'q1': text must be a non-blank string",
        ),
        (
            _table(expect=None),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table(expect="expect = []"),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table(expect='expect = "AUTH-1"'),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table(expect='expect = ["AUTH-1", 2]'),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table() + "latest = 7\n",
            "question 'q1': latest must be a string",
        ),
        (
            _table() + "decision = true\n",
            "question 'q1': decision must be a string",
        ),
        (
            _table() + "source = 7\n",
            "question 'q1': source must be a string",
        ),
        (
            _table() + 'expected = ["AUTH-1"]\n',
            "question 'q1': unknown key 'expected'",
        ),
        (_table() + _table(), "question 'q1': duplicate id"),
    ],
)
def test_load_questions_rejects_each_problem(
    tmp_path: Path, body: str, message: str
) -> None:
    path = _write(tmp_path, body)
    with pytest.raises(ValueError, match=message.replace("PATH", re.escape(str(path)))):
        load_questions(path)


def test_load_questions_names_a_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "none.toml"
    with pytest.raises(ValueError) as caught:
        load_questions(missing)
    assert str(caught.value).startswith(f"{missing}: ")
    assert isinstance(caught.value.__cause__, FileNotFoundError)


def test_load_questions_names_a_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as caught:
        load_questions(tmp_path)
    assert str(caught.value).startswith(f"{tmp_path}: ")
    # Which OSError a directory raises depends on the platform.
    assert isinstance(caught.value.__cause__,
                      (FileNotFoundError, IsADirectoryError, PermissionError))


@pytest.mark.parametrize(
    ("raw", "cause"),
    [
        (b"[[question", tomllib.TOMLDecodeError),
        (b'[[question]]\nid = "\xff\xfe"\n', UnicodeDecodeError),
    ],
)
def test_load_questions_names_the_file_on_a_decode_error(
    tmp_path: Path, raw: bytes, cause: type[Exception]
) -> None:
    path = tmp_path / "questions.toml"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match=re.escape(f"{path}: ")) as caught:
        load_questions(path)
    assert isinstance(caught.value.__cause__, cause)


def test_example_file_loads() -> None:
    questions = load_questions(EXAMPLE)
    assert len(questions) == 2
    assert {q.project for q in questions} == {"AUTH"}


def _answer(snap: Path, method: str, question: Question) -> Answer:
    with snapshot_home(snap) as home:
        conn = db.connect(home / "onigiri.db")
        try:
            return answer(conn, method, question)
        finally:
            conn.close()


def _idents(got: Answer) -> list[str]:
    return [row.ident for row in got.rows]


SESSION = Question(id="q1", project="AUTH", text="session", expect=("AUTH-2",))


def test_a_orders_search_then_next_then_context(snapshot: Path) -> None:
    got = _answer(snapshot, "A", SESSION)
    assert got.method == "A" and got.question == "q1"
    assert got.commands == (
        ("search", "session", "--json"),
        ("next", "--under", "AUTH", "--json"),
        ("context", "AUTH-3", "--json"),
    )
    assert got.rows == (
        Row("AUTH-2", "story"),
        Row("BILL-2", "story"),
        Row("AUTH-3", "task"),
        Row("AUTH", "project"),
        Row("AUTH-1", "epic"),
        Row("rotate-refresh-tokens", "note"),
    )
    assert got.chars > 0 and got.expansions is None


def test_d_includes_every_project_item_and_note(snapshot: Path) -> None:
    got = _answer(snapshot, "D", SESSION)
    assert got.commands == (("tree", "AUTH", "--json"),)
    assert got.rows[:4] == (
        Row("AUTH", "project"),
        Row("AUTH-1", "epic"),
        Row("AUTH-2", "story"),
        Row("AUTH-3", "task"),
    )
    assert set(got.rows[4:]) == {
        Row("rotation-notes", "note"),
        Row("rotate-refresh-tokens", "note"),
    }
    assert len(got.rows) == 6 and got.expansions is None


def test_d_includes_full_note_bodies(tmp_path: Path) -> None:
    seed()
    oni("note", "new", "--title", "Long", "--body", "x" * 20_000)
    oni("link", "long", "documents", "AUTH-2")
    got = _answer(freeze(tmp_path), "D", SESSION)
    assert Row("long", "note") in got.rows
    assert got.chars > 20_000


def test_recall_adds_live_memories_and_expands_when_needed(snapshot: Path) -> None:
    deep = Question(id="q1", project="AUTH", text="session expiry", expect=("AUTH-3",))
    got = _answer(snapshot, "recall", deep)
    assert got.commands == (
        ("recall", "session expiry", "--project", "AUTH", "--json"),
        ("memory", "ls", "--project", "AUTH", "--state", "live", "--json"),
        ("recall", "--expand", "AUTH-2", "--json"),
    )
    assert got.expansions == 1
    assert got.rows == (
        Row("AUTH-2", "story"),
        Row("AUTH-1", "epic"),
        Row("rotate-refresh-tokens", "note"),
        Row("AUTH-3", "task"),
        Row("rotation-notes", "note"),
    )

    direct = Question(id="q2", project="AUTH", text="session expiry", expect=("AUTH-2",))
    got = _answer(snapshot, "recall", direct)
    assert got.expansions == 0
    assert not any("--expand" in argv for argv in got.commands)


def test_recall_keeps_expanding_until_the_latest_task_shows(snapshot: Path) -> None:
    q = Question(id="q1", project="AUTH", text="session expiry", expect=("AUTH-2",),
                 latest="AUTH-3")
    got = _answer(snapshot, "recall", q)
    assert got.expansions == 0  # the expected story was already in the first pass
    assert [argv for argv in got.commands if "--expand" in argv] == [
        ("recall", "--expand", "AUTH-2", "--json"),
    ]
    assert Row("AUTH-3", "task") in got.rows
    assert got.first_pass == 3  # AUTH-2, AUTH-1, and the live memory; AUTH-3 came later
    with snapshot_home(snapshot) as home:
        conn = db.connect(home / "onigiri.db")
        try:
            assert score(conn, q, got).latest is True
        finally:
            conn.close()


def test_recall_stops_expanding_once_both_labels_are_present(snapshot: Path) -> None:
    both = Question(id="q1", project="AUTH", text="session expiry", expect=("AUTH-3",),
                    latest="AUTH-3")
    got = _answer(snapshot, "recall", both)
    assert got.expansions == 1
    assert len([argv for argv in got.commands if "--expand" in argv]) == 1


def test_recall_spends_the_whole_budget_hunting_a_missing_latest(tmp_path: Path) -> None:
    seed()
    for n in range(6):
        oni("add", "--kind", "story", "--title", f"session extra {n}", "--parent", "AUTH-1")
    q = Question(id="q1", project="AUTH", text="session", expect=("AUTH-2",), latest="NOPE-1")
    got = _answer(freeze(tmp_path), "recall", q)
    assert got.expansions == 0
    assert len([argv for argv in got.commands if "--expand" in argv]) == 5


def test_recall_caps_expansions_at_five_and_reports_a_miss(tmp_path: Path) -> None:
    seed()
    for n in range(6):
        oni("add", "--kind", "story", "--title", f"session extra {n}", "--parent", "AUTH-1")
    miss = Question(id="q1", project="AUTH", text="session", expect=("NOPE-1",))
    got = _answer(freeze(tmp_path), "recall", miss)
    expands = [argv for argv in got.commands if "--expand" in argv]
    assert len(expands) == 5
    assert got.expansions is None
    assert got.first_pass < len(got.rows)


def test_d_lists_notes_newest_first(tmp_path: Path) -> None:
    seed()
    with closing(db.connect(config.db_path())) as conn:
        for slug, at in (("rotate-refresh-tokens", "2026-01-01T00:00:00"),
                         ("rotation-notes", "2026-02-01T00:00:00")):
            conn.execute("UPDATE note SET updated_at = ? WHERE slug = ?", (at, slug))
        conn.commit()
    got = _answer(freeze(tmp_path), "D", SESSION)
    # Newest first, not slug order (which would put rotate-refresh-tokens first).
    assert [row.ident for row in got.rows[4:]] == ["rotation-notes", "rotate-refresh-tokens"]


@pytest.mark.parametrize(
    ("extra_stories", "expanded"),
    [
        (6, ["AUTH-2", "AUTH-4", "AUTH-5", "AUTH-6", "AUTH-7"]),  # the first five stories
        # three stories, then the epic, then the note
        (2, ["AUTH-2", "AUTH-4", "AUTH-5", "AUTH-1", "rotate-refresh-tokens"]),
    ],
)
def test_recall_expands_the_first_five_epic_story_and_note_rows_in_order(
    tmp_path: Path, extra_stories: int, expanded: list[str]
) -> None:
    seed()
    for n in range(extra_stories):
        oni("add", "--kind", "story", "--title", f"session extra {n}", "--parent", "AUTH-1")
    miss = Question(id="q1", project="AUTH", text="session", expect=("NOPE-1",))
    got = _answer(freeze(tmp_path), "recall", miss)
    assert [argv for argv in got.commands if "--expand" in argv] == [
        ("recall", "--expand", ident, "--json") for ident in expanded
    ]


def test_a_includes_the_contexts_handoff_evidence_and_blocker_rows(tmp_path: Path) -> None:
    seed()
    oni("note", "new", "--title", "Handoff", "--kind", "handoff", "--body", "next steps")
    oni("link", "handoff", "documents", "AUTH-3")
    oni("note", "new", "--title", "Proof", "--kind", "evidence", "--body", "ran it")
    oni("link", "proof", "documents", "AUTH-3")
    oni("add", "--kind", "task", "--title", "unblock billing", "--parent", "BILL-2")
    oni("link", "BILL-3", "blocks", "AUTH-3")
    # A done blocker no longer blocks `next`, but `context` still lists it.
    oni("set", "BILL-3", "--status", "done", "--expected-revision", "1",
        "--force", "--reason", "fixture")
    got = _answer(freeze(tmp_path), "A", SESSION)
    assert got.commands[-1] == ("context", "AUTH-3", "--json")
    assert got.rows == (
        Row("AUTH-2", "story"),
        Row("BILL-2", "story"),
        Row("AUTH-3", "task"),
        Row("AUTH", "project"),
        Row("AUTH-1", "epic"),
        Row("handoff", "note"),
        Row("rotate-refresh-tokens", "note"),
        Row("proof", "note"),
        Row("BILL-3", "task"),
    )


def test_chars_sum_every_commands_stdout(snapshot: Path) -> None:
    for method in ("A", "recall"):
        got = _answer(snapshot, method, SESSION)
        with snapshot_home(snapshot):
            assert got.chars == sum(len(run_cli(list(argv))[1]) for argv in got.commands)


def test_answers_are_reproducible(snapshot: Path) -> None:
    for method in METHODS:
        assert _answer(snapshot, method, SESSION) == _answer(snapshot, method, SESSION)


def _recall_log_rows(path: Path) -> int:
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT count(*) FROM recall_log").fetchone()[0]


def test_run_leaves_snapshot_untouched(snapshot: Path) -> None:
    before = (hashlib.sha256(snapshot.read_bytes()).hexdigest(), _recall_log_rows(snapshot))
    for method in METHODS:
        _answer(snapshot, method, SESSION)
    with snapshot_home(snapshot) as home:
        conn = db.connect(home / "onigiri.db")
        try:
            answer(conn, "recall", SESSION)
            logged = conn.execute("SELECT count(*) FROM recall_log").fetchone()[0]
        finally:
            conn.close()
    assert logged > 0  # recall logs into the copy, as an agent's call would
    assert (hashlib.sha256(snapshot.read_bytes()).hexdigest(), _recall_log_rows(snapshot)) == before


def test_answer_refuses_to_run_outside_the_snapshot_copy(snapshot: Path) -> None:
    live = config.db_path()  # the store ONIGIRI_HOME names, not the snapshot copy
    before = _recall_log_rows(live)
    conn = db.connect(snapshot, read_only=True)
    try:
        with pytest.raises(ValueError, match=re.escape(
            "answer() must run inside snapshot_home on the snapshot copy"
        )):
            answer(conn, "recall", SESSION)
    finally:
        conn.close()
    assert _recall_log_rows(live) == before


def test_home_restored_after_failure(
    snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = os.environ.get("ONIGIRI_HOME")

    def boom(argv: list[str]) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "main", boom)
    with pytest.raises(RuntimeError, match="boom"):
        _answer(snapshot, "A", SESSION)
    assert os.environ.get("ONIGIRI_HOME") == before


def test_home_unset_before_is_unset_after(
    snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ONIGIRI_HOME")
    with snapshot_home(snapshot) as home:
        assert os.environ["ONIGIRI_HOME"] == str(home)
    assert "ONIGIRI_HOME" not in os.environ


def test_snapshot_home_rejects_a_missing_snapshot(tmp_path: Path) -> None:
    missing = tmp_path / "nope.db"
    before = os.environ.get("ONIGIRI_HOME")
    with pytest.raises(ValueError, match=re.escape(f"snapshot does not exist: {missing}")):
        with snapshot_home(missing):
            pass
    assert os.environ.get("ONIGIRI_HOME") == before


def test_a_snapshot_that_is_not_a_database_is_named(tmp_path: Path) -> None:
    bad = tmp_path / "bad.db"
    bad.write_text("not a database", encoding="utf-8")
    before = os.environ.get("ONIGIRI_HOME")
    with pytest.raises(ValueError, match=re.escape(f"snapshot {bad}: ")), snapshot_home(bad):
        pass
    assert os.environ.get("ONIGIRI_HOME") == before
    with pytest.raises(ValueError, match=re.escape(f"snapshot {bad}: ")):
        run(bad, [FOUND])


def test_methods_answer_on_empty_project(snapshot: Path) -> None:
    empty = Question(id="q1", project="EMPTY", text="session", expect=("AUTH-2",))
    a = _answer(snapshot, "A", empty)
    assert _idents(a) == ["AUTH-2", "BILL-2"]  # search is unscoped; nothing else
    assert a.commands == (
        ("search", "session", "--json"),
        ("next", "--under", "EMPTY", "--json"),
    )
    assert _idents(_answer(snapshot, "D", empty)) == ["EMPTY"]
    got = _answer(snapshot, "recall", empty)
    assert got.rows == () and got.expansions is None
    assert got.commands == (("recall", "session", "--project", "EMPTY", "--json"),)


def test_unknown_method_rejected(snapshot: Path) -> None:
    with pytest.raises(ValueError, match="unknown method 'Z'"):
        _answer(snapshot, "Z", SESSION)


def test_failed_command_names_method_question_exit_code_and_error(snapshot: Path) -> None:
    bad = Question(id="q9", project="NOPE", text="x", expect=("AUTH-1",))
    with pytest.raises(ValueError, match=re.escape(
        "D q9: `oni tree NOPE --json` exited 2: no item with key 'NOPE'"
    )):
        _answer(snapshot, "D", bad)


def test_failed_command_without_a_json_error_reports_the_last_line(
    snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(evaluation, "run_cli", lambda argv: (1, "first\nsecond line\n"))
    with pytest.raises(ValueError, match=re.escape("exited 1: second line")):
        _answer(snapshot, "D", SESSION)


@pytest.fixture
def store(snapshot: Path) -> Iterator[sqlite3.Connection]:
    """A connection to the live store the ``snapshot`` fixture was frozen from."""
    conn = db.connect(config.db_path())
    yield conn
    conn.close()


def _ans(
    *rows: tuple[str, str],
    chars: int = 100,
    expansions: int | None = None,
    first_pass: int | None = None,
) -> Answer:
    first = len(rows) if first_pass is None else first_pass
    return Answer("A", "q1", (), tuple(Row(*r) for r in rows), chars, expansions, first)


#: Five real rows that are neither expected nor "latest".
FILLER = [("AUTH", "project"), ("BILL", "project"), ("AUTH-1", "epic"),
          ("BILL-1", "epic"), ("BILL-2", "story")]


def test_score_metrics(store: sqlite3.Connection) -> None:
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-2", "rotation-notes"),
                 latest="AUTH-3")
    ranked_fifth = _ans(*FILLER[:4], ("rotation-notes", "note"), ("AUTH-3", "task"),
                        chars=321, expansions=2)
    assert score(store, q, ranked_fifth) == Score(
        question="q1", method="A", hit_at_5=True, found=True, rank=5, latest=True,
        decision_current=None, decision_returned=None, unrelated_rate=2 / 6, chars=321,
        expansions=2,
        top=("AUTH", "BILL", "AUTH-1", "BILL-1", "rotation-notes"), withdrawn=(),
    )

    ranked_sixth = score(store, q, _ans(*FILLER, ("AUTH-2", "story")))
    assert (ranked_sixth.hit_at_5, ranked_sixth.found, ranked_sixth.rank) == (False, True, 6)
    assert len(ranked_sixth.top) == 5 and ranked_sixth.latest is False

    nothing = score(store, q, _ans(("AUTH-1", "epic")))
    assert (nothing.hit_at_5, nothing.found, nothing.rank, nothing.latest) == (
        False, False, None, False
    )
    assert score(store, FOUND, _ans(("AUTH-2", "story"))).latest is None
    first_of_two = score(store, q, _ans(("rotation-notes", "note"), ("AUTH-2", "story")))
    assert first_of_two.rank == 1  # the first expected ident among the rows


def test_score_hit_and_rank_ignore_rows_added_by_expansion(
    store: sqlite3.Connection,
) -> None:
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-3",), latest="AUTH-3")
    expanded = score(store, q, _ans(("AUTH-2", "story"), ("AUTH-3", "task"), first_pass=1,
                                    expansions=1))
    assert (expanded.hit_at_5, expanded.rank, expanded.found) == (False, None, True)
    assert expanded.latest is True  # latest may use every row
    assert expanded.top == ("AUTH-2",)  # the method's own first pass
    inside = score(store, q, _ans(("AUTH-3", "task"), ("AUTH-2", "story"), first_pass=1))
    assert (inside.hit_at_5, inside.rank) == (True, 1)


def test_score_decision_currency(store: sqlite3.Connection) -> None:
    oni("memory", "replace", "rotate-refresh-tokens", "--expected-revision", "1",
         "--title", "Rotate every 7 days", "--excerpt", "7 days", "--session", "S2")
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-2",),
                 decision="rotate-every-7-days")
    new, old = ("rotate-every-7-days", "note"), ("rotate-refresh-tokens", "note")
    assert score(store, q, _ans(new)).decision_current is True
    assert score(store, q, _ans(new)).decision_returned is True
    assert score(store, q, _ans(new, old)).decision_current is False  # superseded came back
    assert score(store, q, _ans(new, old)).decision_returned is True
    assert score(store, q, _ans(("AUTH-2", "story"))).decision_current is False  # absent
    assert score(store, q, _ans(new, ("rotation-notes", "note"))).decision_current is True
    assert score(store, q, _ans(new, ("AUTH-2", "story"))).decision_current is True

    oni("memory", "reject", "rotate-every-7-days", "--expected-revision", "1")
    assert score(store, q, _ans(new)).decision_current is False  # now rejected itself


def test_score_records_the_withdrawn_memories_it_found(store: sqlite3.Connection) -> None:
    oni("memory", "replace", "rotate-refresh-tokens", "--expected-revision", "1",
         "--title", "Rotate every 7 days", "--excerpt", "7 days", "--session", "S2")
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-2",),
                 decision="rotate-every-7-days")
    got = score(store, q, _ans(("AUTH-2", "story"), ("rotate-refresh-tokens", "note")))
    assert got.withdrawn == ("rotate-refresh-tokens",) and got.decision_current is False
    assert got.decision_returned is False  # both causes: the decision is missing too
    assert score(store, q, _ans(("AUTH-2", "story"))).withdrawn == ()
    assert score(store, FOUND, _ans(("AUTH-2", "story"))).decision_returned is None


def test_decision_currency_ignores_a_withdrawn_memory_of_another_project(
    store: sqlite3.Connection,
) -> None:
    oni("memory", "record", "--project", "BILL", "--kind", "decision",
         "--title", "Invoice monthly", "--excerpt", "monthly", "--session", "S3")
    oni("memory", "reject", "invoice-monthly", "--expected-revision", "1")
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-2",),
                 decision="rotate-refresh-tokens")
    rows = (("rotate-refresh-tokens", "note"), ("invoice-monthly", "note"))
    got = score(store, q, _ans(*rows))
    assert got.decision_current is True and got.withdrawn == ()
    assert got.unrelated_rate == 0.5  # that row is the unrelated-row rate's concern


def test_score_unrelated_rate_excludes_goals(store: sqlite3.Connection) -> None:
    oni("note", "new", "--title", "Billing notes")
    oni("link", "billing-notes", "documents", "BILL-2")
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-2",))
    rows = (("AUTH-2", "story"), ("AUTH-3", "task"), ("BILL-1", "epic"), ("BILL-2", "story"))
    assert score(store, q, _ans(*rows)).unrelated_rate == 0.5
    with_goal = score(store, q, _ans(*rows, ("some-goal", "goal"), ("other-goal", "goal")))
    assert with_goal.unrelated_rate == 0.5
    notes = (("rotation-notes", "note"), ("billing-notes", "note"))
    assert score(store, q, _ans(*notes)).unrelated_rate == 0.5  # note rule: related_to_project
    assert score(store, q, _ans(("some-goal", "goal"))).unrelated_rate == 0.0
    assert score(store, q, _ans()).unrelated_rate == 0.0


def test_unknown_expected_ident_is_an_error(store: sqlite3.Connection) -> None:
    base = {"id": "q1", "project": "AUTH", "text": "t", "expect": ("AUTH-2",)}
    check_labels(store, [Question(**base, latest="AUTH-3", decision="rotate-refresh-tokens")])
    check_labels(store, [Question(**{**base, "expect": ("rotation-notes",)})])
    for override in ({"expect": ("AUTH-2", "NOPE-9")}, {"latest": "NOPE-9"},
                     {"decision": "NOPE-9"}):
        with pytest.raises(ValueError, match=re.escape(
            "question 'q1': 'NOPE-9' is not in the snapshot"
        )):
            check_labels(store, [Question(**{**base, **override})])
    with pytest.raises(KeyError, match="no project 'NOPE'"):
        check_labels(store, [Question(**{**base, "project": "NOPE"})])
    with pytest.raises(ValueError, match="AUTH-2 is a story, not a project"):
        check_labels(store, [Question(**{**base, "project": "AUTH-2"})])


@pytest.mark.parametrize("ident", ["rotation-notes", "AUTH-2"])
def test_decision_label_must_be_a_memory(store: sqlite3.Connection, ident: str) -> None:
    question = Question(id="q7", project="AUTH", text="t", expect=("AUTH-2",), decision=ident)
    with pytest.raises(ValueError, match=re.escape(
        f"question 'q7': {ident!r} is not a decision memory"
    )):
        check_labels(store, [question])


def test_labels_must_belong_to_the_questions_project(store: sqlite3.Connection) -> None:
    oni("note", "new", "--title", "Billing notes")
    oni("link", "billing-notes", "documents", "BILL-2")
    oni("note", "new", "--title", "Loose note")
    oni("memory", "record", "--project", "BILL", "--kind", "decision",
         "--title", "Invoice monthly", "--excerpt", "monthly", "--session", "S3")
    base = {"id": "q1", "project": "AUTH", "text": "t", "expect": ("AUTH-2",)}
    for override, ident in (
        ({"expect": ("AUTH-2", "BILL-2")}, "BILL-2"),
        ({"expect": ("billing-notes",)}, "billing-notes"),
        ({"expect": ("loose-note",)}, "loose-note"),  # linked to no project
        ({"latest": "BILL-2"}, "BILL-2"),
        ({"decision": "invoice-monthly"}, "invoice-monthly"),
    ):
        with pytest.raises(ValueError, match=re.escape(
            f"question 'q1': {ident!r} is not in project AUTH"
        )):
            check_labels(store, [Question(**{**base, **override})])
    check_labels(store, [Question(**{**base, "project": "BILL", "expect": ("billing-notes",),
                                     "latest": "BILL-2", "decision": "invoice-monthly"})])


def test_decision_label_must_be_current(store: sqlite3.Connection) -> None:
    base = {"id": "q1", "project": "AUTH", "text": "t", "expect": ("AUTH-2",)}
    oni("memory", "replace", "rotate-refresh-tokens", "--expected-revision", "1",
         "--title", "Rotate every 7 days", "--excerpt", "7 days", "--session", "S2")
    check_labels(store, [Question(**base, decision="rotate-every-7-days")])
    oni("memory", "reject", "rotate-every-7-days", "--expected-revision", "1")
    for slug in ("rotate-refresh-tokens", "rotate-every-7-days"):  # superseded, rejected
        with pytest.raises(ValueError, match=re.escape(
            f"question 'q1': {slug!r} is not a current decision"
        )):
            check_labels(store, [Question(**base, decision=slug)])


FOUND = Question(id="q1", project="AUTH", text="session expiry", expect=("AUTH-2",))
#: A never reaches the note; D lists it sixth, after the tree and the newer memory; recall
#: reaches it only by expanding a story.
ONLY_RECALL = Question(id="q2", project="AUTH", text="session expiry", expect=("rotation-notes",))
AT = "2026-10-21T09:30:00"


def test_run_scores_every_question_and_method(snapshot: Path) -> None:
    result = run(snapshot, [FOUND, ONLY_RECALL], questions_file="qs.toml", at=AT)
    assert (result.snapshot, result.questions, result.at) == (str(snapshot.resolve()), 2, AT)
    assert [(s.question, s.method) for s in result.scores] == [
        (q, m) for q in ("q1", "q2") for m in METHODS
    ]
    assert [s.hit_at_5 for s in result.scores] == [True, True, True, False, False, False]
    assert [s.rank for s in result.scores][3:] == [None, 6, None]
    assert [s.found for s in result.scores][3:] == [False, True, True]
    assert result.scores[5].expansions == 1
    assert result.labels == (FOUND, ONLY_RECALL)
    assert result.questions_file == "qs.toml"


def test_run_records_the_snapshots_sha256_before_copying(snapshot: Path) -> None:
    digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    assert run(snapshot, [FOUND], at=AT).snapshot_sha256 == digest


def test_run_defaults_to_now_and_checks_labels_first(snapshot: Path) -> None:
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", run(snapshot, [FOUND]).at)
    bad = Question(id="q3", project="AUTH", text="x", expect=("NOPE-1",))
    with pytest.raises(ValueError, match="question 'q3': 'NOPE-1' is not in the snapshot"):
        run(snapshot, [FOUND, bad])


def test_run_names_a_snapshot_it_cannot_read(snapshot: Path) -> None:
    snapshot.chmod(0)
    try:
        if os.access(snapshot, os.R_OK):  # running as root: permissions do not apply
            pytest.skip("the snapshot is readable despite chmod 0")
        with pytest.raises(ValueError) as caught:
            run(snapshot, [FOUND])
        assert str(caught.value).startswith(f"{snapshot}: ")
        assert isinstance(caught.value.__cause__, PermissionError)
    finally:
        snapshot.chmod(0o644)


def test_run_names_a_snapshot_it_cannot_open(snapshot: Path, tmp_path: Path) -> None:
    newer = tmp_path / "newer.db"
    with closing(sqlite3.connect(snapshot)) as source, closing(sqlite3.connect(newer)) as dest:
        source.backup(dest)
        dest.execute("PRAGMA user_version = 99")
        dest.commit()
    with pytest.raises(ValueError, match=re.escape(f"snapshot {newer}: ")) as caught:
        run(newer, [FOUND])
    assert "newer than supported" in str(caught.value)
    assert isinstance(caught.value.__cause__, RuntimeError)


def test_run_migrates_an_older_snapshot_before_checking_labels(
    snapshot: Path, tmp_path: Path
) -> None:
    older = tmp_path / "older.db"
    with closing(sqlite3.connect(snapshot)) as source, closing(sqlite3.connect(older)) as dest:
        source.backup(dest)
        dest.execute("ALTER TABLE item DROP COLUMN last_check")  # a v2 store has no such column
        dest.execute("PRAGMA user_version = 2")
        dest.commit()
    latest = Question(id="q1", project="AUTH", text="session expiry", expect=("AUTH-2",),
                      latest="AUTH-3")
    assert len(run(older, [latest], at=AT).scores) == 3


def test_run_works_on_a_snapshot_without_the_memory_table(
    snapshot: Path, tmp_path: Path
) -> None:
    bare = tmp_path / "bare.db"
    with closing(sqlite3.connect(snapshot)) as source, closing(sqlite3.connect(bare)) as dest:
        source.backup(dest)
        dest.execute("DROP TABLE memory")
        dest.commit()
    assert len(run(bare, [FOUND], at=AT).scores) == 3


def test_report_lists_every_miss(snapshot: Path) -> None:
    report = render_report(run(snapshot, [FOUND, ONLY_RECALL], at=AT))
    assert "Pass bar: not set (ONI-54)." in report.split("## Summary")[0]
    assert f"`{snapshot.resolve()}`" in report and AT in report and "Questions: 2" in report
    misses = report.split("## Misses")[1]
    assert "- **q2** (A): session expiry" in misses
    assert "expected: any of `rotation-notes`" in misses
    assert "missed: hit@5" in misses
    assert "- **q2** (D)" in misses  # found, but not in D's first five rows
    assert "- **q2** (recall)" in misses  # found, but only after an --expand call
    assert "q1" not in misses
    assert "No misses." not in misses


def test_report_gives_the_cause_of_each_miss(snapshot: Path) -> None:
    misses = render_report(run(snapshot, [FOUND, ONLY_RECALL], at=AT)).split("## Misses")[1]
    a, rest = misses.split("- **q2** (D)")
    d, recall_entry = rest.split("- **q2** (recall)")
    assert "hit@5 never returned" in a and "found at rank" not in a
    assert "hit@5 found at rank 6" in d and "never returned" not in d
    assert "hit@5 found only by --expand" in recall_entry


def test_report_ties_itself_to_its_inputs(snapshot: Path) -> None:
    digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    result = run(snapshot, [FOUND], questions_file="/work/questions.toml", at=AT)
    header = render_report(result).split("## Summary")[0]
    assert f"- Snapshot: `{snapshot.resolve()}`" in header
    assert f"- Snapshot sha256: `{digest}`" in header
    assert "- Questions file: `/work/questions.toml`" in header


def test_report_explains_the_methods() -> None:
    header = render_report(Run("s.db", 0, (), AT, (), "q.toml", "ab" * 32)).split("## Summary")[0]
    assert "Methods" in header
    assert "A = unscoped search, then next, then context (rows in that order)." in header
    assert ("D = full tree in tree order, then every project note, so its hit@5 reflects"
            " tree order and Found is the meaningful D column.") in header
    assert ("recall = scoped recall, plus live memories when it reports any, plus up to 5"
            " --expand calls; expansions counted until an expected record appears.") in header


def test_report_says_no_misses_when_clean(snapshot: Path) -> None:
    report = render_report(run(snapshot, [FOUND], at=AT))
    assert report.split("## Misses")[1].strip() == "No misses."


def test_report_flags_a_stale_latest_and_decision() -> None:
    q = Question(id="q1", project="AUTH", text="session expiry", expect=("AUTH-2",),
                 latest="AUTH-3", decision="use-jwt", source="ONI-3 notes")
    result = Run(
        snapshot="s.db", questions=1, at=AT, labels=(q,), questions_file="q.toml",
        snapshot_sha256="0" * 64,
        scores=(_score("A", "q1", True, latest=False, decision_current=False,
                       top=("AUTH-2",)),),
    )
    misses = render_report(result).split("## Misses")[1]
    assert "missed: latest, decision" in misses
    assert "latest `AUTH-3`" in misses and "decision `use-jwt`" in misses
    assert "latest AUTH-3 not returned" in misses
    assert "decision use-jwt not returned" in misses
    assert "  - source: ONI-3 notes" in misses


def test_report_names_the_withdrawn_decisions_that_came_back() -> None:
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-2",), decision="use-jwt")
    scores = (_score("D", "q1", True, decision_current=False, decision_returned=True,
                     withdrawn=("old-a", "old-b")),)
    misses = render_report(Run("s.db", 1, scores, AT, (q,), "q.toml", "0" * 64)
                           ).split("## Misses")[1]
    assert "withdrawn decision returned: old-a, old-b" in misses
    assert "not returned" not in misses
    assert "source:" not in misses  # only when the question has one


def test_report_gives_both_causes_when_the_decision_is_missing_and_a_withdrawn_one_came_back(
) -> None:
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-2",), decision="use-jwt")
    scores = (_score("D", "q1", True, decision_current=False, decision_returned=False,
                     withdrawn=("old-a",)),)
    misses = render_report(Run("s.db", 1, scores, AT, (q,), "q.toml", "0" * 64)
                           ).split("## Misses")[1]
    assert ("cause: decision use-jwt not returned; withdrawn decision returned: old-a"
            in misses)


def test_report_says_a_recall_miss_was_found_only_by_expansion() -> None:
    q = Question(id="q1", project="AUTH", text="t", expect=("AUTH-3",))
    scores = (_score("recall", "q1", False, found=True, rank=None, expansions=1),)
    misses = render_report(Run("s.db", 1, scores, AT, (q,), "q.toml", "0" * 64)
                           ).split("## Misses")[1]
    assert "hit@5 found only by --expand" in misses and "never returned" not in misses


def _score(method: str, question: str, hit: bool, **over: object) -> Score:
    fields = dict(found=hit, rank=1 if hit else None, latest=None, decision_current=None,
                  decision_returned=None, unrelated_rate=0.0, chars=100, expansions=None,
                  top=("AUTH-2",), withdrawn=())
    return Score(question, method, hit, **{**fields, **over})  # type: ignore[arg-type]


def _run(*scores: Score, labels: tuple[Question, ...] = ()) -> Run:
    return Run("s.db", len(labels), scores, AT, labels, "q.toml", "0" * 64)


def test_report_summary_rates() -> None:
    labels = tuple(Question(id=f"q{n}", project="AUTH", text="t", expect=("AUTH-2",))
                   for n in (1, 2, 3))
    scores = (
        _score("A", "q1", True, chars=50),
        _score("recall", "q1", True, latest=True, unrelated_rate=0.0, chars=100, expansions=0),
        _score("recall", "q2", True, latest=False, unrelated_rate=0.5, chars=300, expansions=2),
        _score("recall", "q3", False, found=True, unrelated_rate=0.25, chars=200,
               expansions=None),
    )
    report = render_report(_run(*scores, labels=labels))
    summary = report.split("## Summary")[1].split("## ")[0]
    assert "| A | 100% | 100% | – | – | 0% | 50 | 50 | – |" in summary
    assert ("| recall | 67% | 100% | 50% | – | 25% | 200 | 300 |"
            " 0: 1 · 1: 0 · 2: 1 · 3: 0 · 4: 0 · 5: 0 · miss: 1 |") in summary
    assert "| D |" not in summary  # only methods that were run


def test_report_per_question_table_marks_hits_and_misses() -> None:
    labels = (Question(id="q1", project="AUTH", text="t", expect=("AUTH-2",)),)
    scores = (_score("A", "q1", True, chars=1234, top=("AUTH-2", "AUTH-3")),
              _score("D", "q1", False, top=()),
              _score("recall", "q1", False, found=True, rank=None, top=()))
    table = render_report(_run(*scores, labels=labels)).split("## Questions")[1]
    assert "| Question | Method | hit@5 | Found | Chars | Top 5 |" in table
    assert "| q1 | A | ✓ | ✓ | 1234 | `AUTH-2`, `AUTH-3` |" in table
    assert "| q1 | D | ✗ | ✗ | 100 | – |" in table
    assert "| q1 | recall | ✗ | ✓ | 100 | – |" in table


def test_report_escapes_pipes_in_table_cells() -> None:
    labels = (Question(id="a|b", project="AUTH", text="what | why", expect=("AUTH-2",)),)
    scores = (_score("A", "a|b", True, top=("x|y", "AUTH-2")),)
    table = render_report(_run(*scores, labels=labels)).split("## Questions")[1]
    (row,) = (line for line in table.splitlines() if line.startswith("| a"))
    assert row == "| a\\|b | A | ✓ | ✓ | 100 | `x\\|y`, `AUTH-2` |"
    assert len(re.split(r"(?<!\\)\|", row)) == 8  # six cells, however many pipes they hold


def test_report_says_when_no_questions_file_was_given(snapshot: Path) -> None:
    header = render_report(run(snapshot, [FOUND], at=AT)).split("## Summary")[0]
    assert "- Questions file: (not given)" in header
    assert "``" not in header


def test_write_report_names_the_file_by_run_date_and_refuses_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = _run()
    path = write_report(result)
    assert path == Path("docs/reports/2026-10-21-recall-eval.md")
    assert path.read_text(encoding="utf-8") == render_report(result)
    with pytest.raises(ValueError, match=re.escape(
        f"report already exists: {path}; pass --report to choose another path"
    )):
        write_report(result)
    assert path.read_text(encoding="utf-8") == render_report(result)


def test_write_report_never_replaces_a_file_that_appears_after_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "r.md"
    target.write_text("mine", encoding="utf-8")
    monkeypatch.setattr(evaluation_report, "report_path", lambda at, path: path)  # skip the check
    with pytest.raises(ValueError, match=re.escape(f"report already exists: {target}")):
        write_report(_run(), target)
    assert target.read_text(encoding="utf-8") == "mine"


def test_write_report_names_the_path_it_cannot_write(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(f"{blocker / 'r.md'}: ")):
        write_report(_run(), blocker / "r.md")


def _log(conn: sqlite3.Connection, query: str | None, *, project: str = "AUTH",
         mode: str = "recall", returned: tuple[str, ...] = (), at: str = AT) -> None:
    recall.log_call(conn, mode=mode, actor="human", project=project, anchor=None,
                    query=query, returned=list(returned), chars=1, at=at)


def test_candidates_group_and_order(conn: sqlite3.Connection) -> None:
    _log(conn, "session expiry", returned=("AUTH-1",), at="2026-10-21T01:00:00")
    _log(conn, "billing", returned=("BILL-1",), at="2026-10-21T02:00:00")
    _log(conn, "  session   expiry ", returned=("AUTH-2", "AUTH-3"), at="2026-10-21T03:00:00")
    _log(conn, "session expiry", returned=("AUTH-4",), at="2026-10-21T04:00:00")
    _log(conn, None, mode="expand", at="2026-10-21T05:00:00")
    _log(conn, "   ", at="2026-10-21T06:00:00")
    _log(conn, None, at="2026-10-21T07:00:00")
    assert candidates(conn) == [
        Candidate("AUTH", "session expiry", 3, "2026-10-21T04:00:00", ("AUTH-4",)),
        Candidate("AUTH", "billing", 1, "2026-10-21T02:00:00", ("BILL-1",)),
    ]


def test_candidates_skip_a_query_of_only_tabs_and_newlines(conn: sqlite3.Connection) -> None:
    _log(conn, "\t\n ", at="2026-10-21T01:00:00")  # SQL trim() only strips spaces
    _log(conn, "tokens\texpiry", at="2026-10-21T02:00:00")
    assert [c.query for c in candidates(conn)] == ["tokens expiry"]


def test_candidates_keep_case_and_split_by_project(conn: sqlite3.Connection) -> None:
    _log(conn, "Session", project="AUTH", at="2026-10-21T01:00:00")
    _log(conn, "session", project="AUTH", at="2026-10-21T02:00:00")
    _log(conn, "session", project="BILL", at="2026-10-21T03:00:00")
    assert [(c.project, c.query, c.calls) for c in candidates(conn)] == [
        ("BILL", "session", 1), ("AUTH", "session", 1), ("AUTH", "Session", 1),
    ]


def test_candidates_filter_by_project(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=AT)
    items.create_item(conn, kind="project", title="Billing", project_slug="BILL", at=AT)
    items.create_item(conn, kind="project", title="Empty", project_slug="EMPTY", at=AT)
    epic = items.create_item(conn, kind="epic", title="v1", parent_key="AUTH", at=AT).key
    _log(conn, "tokens", project="AUTH")
    _log(conn, "invoices", project="BILL")
    assert [c.query for c in candidates(conn, project="AUTH")] == ["tokens"]
    assert candidates(conn, project="EMPTY") == []
    with pytest.raises(KeyError, match="no project 'NOPE'"):
        candidates(conn, project="NOPE")
    with pytest.raises(ValueError, match=f"{epic} is an epic, not a project"):
        candidates(conn, project=epic)


@pytest.mark.parametrize("limit", [0, -1, 201])
def test_candidates_limit_validated(conn: sqlite3.Connection, limit: int) -> None:
    with pytest.raises(ValueError, match="limit must be an integer from 1 to 200"):
        candidates(conn, limit=limit)


def test_candidates_limit_caps_the_list(conn: sqlite3.Connection) -> None:
    for n in range(4):
        _log(conn, f"q{n}", at=f"2026-10-21T0{n}:00:00")
    assert [c.query for c in candidates(conn, limit=2)] == ["q3", "q2"]
    assert len(candidates(conn, limit=200)) == 4


def test_candidates_tolerate_a_store_without_recall_log(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE recall_log")
    assert candidates(conn) == []
