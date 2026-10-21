import json
import os
import re
from pathlib import Path

import pytest
from test_evaluation import snapshot

from onigiri import cli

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
    assert json.loads(capsys.readouterr().out) == {"error": f"report already exists: {report}"}
    assert report.read_text(encoding="utf-8") == "mine"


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
    assert set(out) == {"snapshot", "questions", "scores", "at", "labels"}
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
