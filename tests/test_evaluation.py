import re
import tomllib
from pathlib import Path

import pytest

from onigiri.evaluation import Question, load_questions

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
        'decision = "use-jwt"\n\n'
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
    )
    assert bare == Question(
        id="q2", project="AUTH", text="why?", expect=("AUTH-1",),
        latest=None, decision=None,
    )
    assert isinstance(bare.expect, tuple)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (None, "PATH: No such file or directory"),
        ("# nothing here\n", "PATH: no \\[\\[question\\]\\] tables"),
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
            _table() + 'expected = ["AUTH-1"]\n',
            "question 'q1': unknown key 'expected'",
        ),
        (_table() + _table(), "question 'q1': duplicate id"),
    ],
)
def test_load_questions_rejects_each_problem(
    tmp_path: Path, body: str | None, message: str
) -> None:
    path = tmp_path / "questions.toml" if body is None else _write(tmp_path, body)
    with pytest.raises(ValueError, match=message.replace("PATH", re.escape(str(path)))):
        load_questions(path)


def test_load_questions_rejects_a_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=re.escape(f"{tmp_path}: Is a directory")):
        load_questions(tmp_path)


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
