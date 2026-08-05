import dataclasses
import plistlib
from pathlib import Path

import pytest

from onigiri import agents

EXE = Path("/opt/onigiri/bin/oni")


def _plist(agent: agents.Agent, tmp_path: Path) -> dict:
    return plistlib.loads(agents.plist(agent, executable=EXE, log_dir=tmp_path))


def _by_name(name: str) -> agents.Agent:
    return next(a for a in agents.AGENTS if a.name == name)


def test_there_are_four_agents() -> None:
    assert {a.name for a in agents.AGENTS} == {
        "morning-brief", "evening-digest", "markdown-export", "calendar",
    }


def test_labels_are_prefixed(tmp_path: Path) -> None:
    for agent in agents.AGENTS:
        assert _plist(agent, tmp_path)["Label"] == f"local.onigiri.{agent.name}"


def test_every_agent_logs_somewhere(tmp_path: Path) -> None:
    for agent in agents.AGENTS:
        data = _plist(agent, tmp_path)
        assert data["StandardOutPath"].startswith(str(tmp_path))
        assert data["StandardErrorPath"].startswith(str(tmp_path))


def test_program_arguments_start_with_an_absolute_path(tmp_path: Path) -> None:
    for agent in agents.AGENTS:
        argv = _plist(agent, tmp_path)["ProgramArguments"]
        assert Path(argv[0]).is_absolute()
        assert argv[0] == str(EXE)


def test_weekday_agents_fire_monday_to_friday(tmp_path: Path) -> None:
    data = _plist(_by_name("morning-brief"), tmp_path)
    assert [e["Weekday"] for e in data["StartCalendarInterval"]] == [1, 2, 3, 4, 5]
    assert {e["Hour"] for e in data["StartCalendarInterval"]} == {7}


def test_the_digest_fires_in_the_evening(tmp_path: Path) -> None:
    data = _plist(_by_name("evening-digest"), tmp_path)
    assert {e["Hour"] for e in data["StartCalendarInterval"]} == {18}


def test_the_nightly_export_has_no_weekday(tmp_path: Path) -> None:
    data = _plist(_by_name("markdown-export"), tmp_path)
    assert len(data["StartCalendarInterval"]) == 1
    assert "Weekday" not in data["StartCalendarInterval"][0]


def test_the_calendar_agent_stays_up(tmp_path: Path) -> None:
    data = _plist(_by_name("calendar"), tmp_path)
    assert data["KeepAlive"] is True
    assert data["RunAtLoad"] is True
    assert "StartCalendarInterval" not in data


def test_scheduled_agents_do_not_run_at_load(tmp_path: Path) -> None:
    # RunAtLoad on a 7am job means it also fires whenever you log in.
    assert _plist(_by_name("morning-brief"), tmp_path)["RunAtLoad"] is False


# ======================================================================
# WAVE 4 — UNCOMMENT THIS TEST
#
# This test asserts every launchd agent invokes a real CLI subcommand, so a
# renamed subcommand cannot leave a job quietly failing. It cannot run until
# Tasks 3-6 land the `brief`, `digest`, `export`, and `serve-ics` commands.
#
# Uncomment it during the wave 4 integration pass, once all four exist.
# Do NOT re-add a PENDING/allowlist escape hatch to make it pass early --
# that makes the assertion vacuous, which is why it was removed.
# ======================================================================
# def test_every_agent_invokes_a_real_subcommand() -> None:
#     """A renamed subcommand must not leave a launchd job quietly failing."""
#     parser = cli._build_parser()
#     actions = [a for a in parser._actions if hasattr(a, "choices") and a.choices]
#     known = {name for action in actions for name in action.choices}
#     for agent in agents.AGENTS:
#         assert agent.args[0] in known


def test_install_writes_nothing_by_default(tmp_path: Path) -> None:
    target = tmp_path / "LaunchAgents"
    planned = agents.install(
        executable=EXE, log_dir=tmp_path / "logs", target_dir=target
    )
    assert len(planned) == len(agents.AGENTS)
    assert not target.exists()


def test_install_writes_behind_the_flag(tmp_path: Path) -> None:
    target = tmp_path / "LaunchAgents"
    planned = agents.install(
        executable=EXE, log_dir=tmp_path / "logs", target_dir=target, write=True
    )
    for path, data in planned:
        assert path.read_bytes() == data
        assert plistlib.loads(path.read_bytes())["Label"].startswith("local.onigiri.")


def test_install_names_files_after_the_label(tmp_path: Path) -> None:
    planned = agents.install(
        executable=EXE, log_dir=tmp_path / "logs", target_dir=tmp_path / "out"
    )
    names = sorted(path.name for path, _ in planned)
    assert names[0].startswith("local.onigiri.")
    assert all(name.endswith(".plist") for name in names)


def test_agent_is_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        agents.AGENTS[0].name = "nope"  # type: ignore[misc]
