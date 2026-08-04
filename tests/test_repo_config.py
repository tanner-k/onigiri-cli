from pathlib import Path

import pytest

from onigiri import repos

GOOD = """\
[project]
key = "AUTH"

[commands]
test    = "uv run pytest --junitxml={report} {target}"
collect = "uv run pytest --collect-only -q {target}"
lint    = "uv run ruff check"

[limits]
timeout = 120
"""


@pytest.fixture
def repo(conn, tmp_path: Path):
    d = tmp_path / "auth"
    d.mkdir()
    return repos.add_repo(conn, d)


def _write(repo, text: str) -> None:
    Path(repo.path, repos.CONFIG_NAME).write_text(text, encoding="utf-8")


def test_load_config_reads_every_field(repo) -> None:
    _write(repo, GOOD)
    cfg = repos.load_config(repo)
    assert cfg.key == "AUTH"
    assert cfg.test == "uv run pytest --junitxml={report} {target}"
    assert cfg.collect == "uv run pytest --collect-only -q {target}"
    assert cfg.lint == "uv run ruff check"
    assert cfg.timeout == 120


def test_timeout_defaults_to_300(repo) -> None:
    _write(repo, '[commands]\ntest = "pytest --junitxml={report} {target}"\n')
    assert repos.load_config(repo).timeout == repos.DEFAULT_TIMEOUT


def test_absent_commands_are_none_not_an_error(repo) -> None:
    _write(repo, '[project]\nkey = "AUTH"\n')
    cfg = repos.load_config(repo)
    assert cfg.test is None and cfg.collect is None and cfg.lint is None


def test_missing_file_names_the_file_and_the_repo(repo) -> None:
    with pytest.raises(repos.ConfigError) as exc:
        repos.load_config(repo)
    message = str(exc.value)
    assert repos.CONFIG_NAME in message
    assert repo.identity in message


def test_malformed_toml_names_the_file_and_the_repo(repo) -> None:
    _write(repo, "[commands\ntest = nope")
    with pytest.raises(repos.ConfigError) as exc:
        repos.load_config(repo)
    message = str(exc.value)
    assert repos.CONFIG_NAME in message
    assert repo.identity in message


def test_commands_must_be_a_table(repo) -> None:
    _write(repo, 'commands = "pytest"\n')
    with pytest.raises(repos.ConfigError, match=r"\[commands\] must be a table"):
        repos.load_config(repo)


def test_a_command_must_be_a_string(repo) -> None:
    _write(repo, "[commands]\ntest = 42\n")
    with pytest.raises(repos.ConfigError, match="commands.test must be a string"):
        repos.load_config(repo)


def test_a_test_command_without_a_report_slot_is_rejected(repo) -> None:
    """Without a report there is nothing to read a verdict from but the exit
    code, and an exit code is not evidence the target ran."""
    _write(repo, '[commands]\ntest = "uv run pytest {target}"\n')
    with pytest.raises(repos.ConfigError) as exc:
        repos.load_config(repo)
    message = str(exc.value)
    assert "{report}" in message
    assert repos.CONFIG_NAME in message
    assert repo.identity in message


def test_only_the_test_command_needs_a_report_slot(repo) -> None:
    # `collect` is a dry run and `lint` has no per-test result at all.
    _write(
        repo,
        "[commands]\n"
        'test    = "uv run pytest --junitxml={report} {target}"\n'
        'collect = "uv run pytest --collect-only -q {target}"\n'
        'lint    = "uv run ruff check"\n',
    )
    assert repos.load_config(repo).collect == "uv run pytest --collect-only -q {target}"


def test_a_repo_with_no_test_command_at_all_still_loads(repo) -> None:
    _write(repo, '[commands]\nlint = "uv run ruff check"\n')
    assert repos.load_config(repo).test is None


def test_timeout_must_be_a_positive_int(repo) -> None:
    _write(repo, "[limits]\ntimeout = 0\n")
    with pytest.raises(repos.ConfigError, match="limits.timeout"):
        repos.load_config(repo)


def test_timeout_rejects_a_bool_disguised_as_an_int(repo) -> None:
    # bool is a subclass of int in Python; `timeout = true` must not become 1.
    _write(repo, "[limits]\ntimeout = true\n")
    with pytest.raises(repos.ConfigError, match="limits.timeout"):
        repos.load_config(repo)


def test_require_command_returns_the_template(repo) -> None:
    _write(repo, GOOD)
    cfg = repos.load_config(repo)
    assert repos.require_command(repo, cfg, "test") == (
        "uv run pytest --junitxml={report} {target}"
    )


def test_require_command_refuses_rather_than_guessing(repo) -> None:
    _write(repo, '[project]\nkey = "AUTH"\n')
    cfg = repos.load_config(repo)
    with pytest.raises(repos.ConfigError) as exc:
        repos.require_command(repo, cfg, "test")
    message = str(exc.value)
    assert "[commands].test" in message
    assert repos.CONFIG_NAME in message
    assert repo.identity in message
    # It must not have invented pytest, npm test, or anything else. Checked
    # against the message with repo.identity stripped out: identity is an
    # absolute tmp_path-derived path, which on every pytest run itself
    # contains the literal substring "pytest" (pytest-of-<user>/pytest-<n>/...),
    # unrelated to whether the code invented a command.
    assert "pytest" not in message.replace(repo.identity, "")
