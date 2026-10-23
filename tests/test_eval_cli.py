import hashlib
import json
import os
import re
from pathlib import Path

import pytest
from eval_helpers import oni, seed

from onigiri import cli, config, db, evaluation, keys, recall

QUESTIONS = (
    '[[question]]\nid = "q1"\nproject = "AUTH"\ntext = "session expiry"\n'
    'expect = ["AUTH-2"]\n\n'
    '[[question]]\nid = "q2"\nproject = "AUTH"\ntext = "session expiry"\n'
    'expect = ["rotation-notes"]\n'
)


@pytest.fixture
def questions(tmp_path: Path) -> Path:
    path = tmp_path / "questions.toml"
    path.write_text(QUESTIONS, encoding="utf-8")
    return path


def _eval(*argv: str) -> int:
    return cli.main(["eval", "run", *argv])


def test_eval_run_writes_report(
    snapshot: Path, questions: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "r.md"
    capsys.readouterr()
    assert _eval(str(questions), "--snapshot", str(snapshot), "--report", str(report)) == 0
    assert capsys.readouterr().out == f"{report}\n"
    text = report.read_text(encoding="utf-8")
    assert "Pass bar: not set (ONI-54)." in text and "- **q2** (A)" in text


def test_eval_run_report_header_ties_the_report_to_its_inputs(
    snapshot: Path, questions: Path, tmp_path: Path
) -> None:
    report = tmp_path / "r.md"
    assert _eval(str(questions), "--snapshot", str(snapshot), "--report", str(report)) == 0
    header = report.read_text(encoding="utf-8").split("## Summary")[0]
    assert f"- Questions file: `{questions.resolve()}`" in header
    assert f"- Snapshot: `{snapshot.resolve()}`" in header
    assert f"`{hashlib.sha256(snapshot.read_bytes()).hexdigest()}`" in header


def test_eval_run_defaults_the_report_into_docs_reports(
    snapshot: Path, questions: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    capsys.readouterr()
    assert _eval(str(questions), "--snapshot", str(snapshot)) == 0
    printed = capsys.readouterr().out.strip()
    assert re.fullmatch(r"docs/reports/\d{4}-\d\d-\d\d-recall-eval\.md", printed)
    assert (work / printed).is_file()


def test_eval_run_refuses_existing_report(
    snapshot: Path, questions: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "r.md"
    report.write_text("mine", encoding="utf-8")
    capsys.readouterr()
    assert _eval(str(questions), "--snapshot", str(snapshot), "--report", str(report),
                 "--json") == 2
    assert json.loads(capsys.readouterr().out) == {
        "error": f"report already exists: {report}; pass --report to choose another path"
    }
    assert report.read_text(encoding="utf-8") == "mine"


def test_eval_run_refuses_an_existing_report_before_running(
    snapshot: Path, questions: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("evaluation.run must not start")

    monkeypatch.setattr(evaluation, "run", never)
    report = tmp_path / "r.md"
    report.write_text("mine", encoding="utf-8")
    assert _eval(str(questions), "--snapshot", str(snapshot), "--report", str(report)) == 2
    assert "report already exists" in capsys.readouterr().err

    # The default path is checked too, by the date the run would be stamped with.
    monkeypatch.setattr(keys, "now", lambda: "2026-10-21T09:30:00")
    work = tmp_path / "work"
    (work / "docs/reports").mkdir(parents=True)
    (work / "docs/reports/2026-10-21-recall-eval.md").write_text("mine", encoding="utf-8")
    monkeypatch.chdir(work)
    assert _eval(str(questions), "--snapshot", str(snapshot)) == 2
    err = capsys.readouterr().err
    assert "report already exists: docs/reports/2026-10-21-recall-eval.md" in err


def test_eval_run_missing_snapshot_exit_2(
    questions: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "nope.db"
    assert _eval(str(questions), "--snapshot", str(missing), "--report",
                 str(tmp_path / "r.md")) == 2
    assert f"snapshot does not exist: {missing}" in capsys.readouterr().err
    assert not (tmp_path / "r.md").exists()


def test_eval_run_bad_questions_exit_2(
    snapshot: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "none.toml"
    assert _eval(str(missing), "--snapshot", str(snapshot)) == 2
    assert str(missing) in capsys.readouterr().err


def test_eval_run_requires_a_snapshot(questions: Path) -> None:
    assert _eval(str(questions)) == 2


def test_eval_run_json(
    snapshot: Path, questions: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "r.md"
    capsys.readouterr()
    assert _eval(str(questions), "--snapshot", str(snapshot), "--report", str(report),
                 "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out) == {"report", "snapshot", "questions", "scores", "at", "labels",
                        "questions_file", "snapshot_sha256"}
    assert out["report"] == str(report)
    assert out["questions"] == 2 and len(out["scores"]) == 6
    assert out["scores"][0]["method"] == "A" and out["labels"][1]["id"] == "q2"
    assert report.is_file()


def test_eval_run_never_creates_or_opens_the_real_store(
    snapshot: Path, questions: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("ONIGIRI_HOME", str(empty))
    assert _eval(str(questions), "--snapshot", str(snapshot), "--report",
                 str(tmp_path / "r.md")) == 0
    assert list(empty.iterdir()) == []
    assert os.environ["ONIGIRI_HOME"] == str(empty)


def test_eval_candidates_human_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    seed()
    for _ in range(2):
        oni("recall", "session expiry", "--project", "AUTH")
    oni("recall", "rotate", "--project", "AUTH", "--json")
    oni("recall", "--expand", "AUTH-2")
    capsys.readouterr()
    assert cli.main(["eval", "candidates"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert re.fullmatch(r"AUTH     2×  session expiry  → .*AUTH-2.*", lines[0])
    assert lines[1].startswith("AUTH     1×  rotate  → ")
    assert cli.main(["eval", "candidates", "--json", "--limit", "1", "--project", "AUTH"]) == 0
    (first,) = json.loads(capsys.readouterr().out)
    assert set(first) == {"project", "query", "calls", "last", "returned"}
    assert first["calls"] == 2 and isinstance(first["returned"], list)


def test_eval_candidates_lists_only_the_first_five_returned(
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed()
    conn = db.connect(config.home() / "onigiri.db")
    try:
        recall.log_call(conn, mode="recall", actor="human", project="AUTH", anchor=None,
                        query="many", returned=[f"AUTH-{n}" for n in range(1, 8)], chars=1)
    finally:
        conn.close()
    capsys.readouterr()
    assert cli.main(["eval", "candidates"]) == 0
    (line,) = capsys.readouterr().out.splitlines()
    assert line.endswith("many  → AUTH-1, AUTH-2, AUTH-3, AUTH-4, AUTH-5")


def test_eval_candidates_empty(capsys: pytest.CaptureFixture[str]) -> None:
    seed()
    capsys.readouterr()
    assert cli.main(["eval", "candidates"]) == 0
    assert capsys.readouterr().out == "No logged recall queries.\n"
    assert cli.main(["eval", "candidates", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_eval_candidates_never_creates_or_migrates_the_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty"
    monkeypatch.setenv("ONIGIRI_HOME", str(empty))
    assert cli.main(["eval", "candidates"]) == 0
    assert capsys.readouterr().out == "No logged recall queries.\n"
    assert not empty.exists()


def test_eval_candidates_on_a_store_without_recall_log(
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed()
    path = config.home() / "onigiri.db"
    conn = db.connect(path)
    conn.execute("DROP TABLE recall_log")
    conn.commit()
    conn.close()
    before = path.read_bytes()
    capsys.readouterr()
    assert cli.main(["eval", "candidates", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert path.read_bytes() == before


def test_eval_candidates_reports_an_unreadable_store_as_exit_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed()
    path = config.home() / "onigiri.db"
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):  # running as root: permissions do not apply
            pytest.skip("the store is readable despite chmod 0")
        capsys.readouterr()
        assert cli.main(["eval", "candidates", "--json"]) == 2
        assert "unable to open database file" in json.loads(capsys.readouterr().out)["error"]
    finally:
        path.chmod(0o644)


def test_eval_candidates_unknown_project_and_bad_limit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed()
    capsys.readouterr()
    assert cli.main(["eval", "candidates", "--project", "NOPE", "--json"]) == 2
    assert json.loads(capsys.readouterr().out) == {"error": "no project 'NOPE'"}
    assert cli.main(["eval", "candidates", "--limit", "0"]) == 2
