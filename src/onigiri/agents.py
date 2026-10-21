"""launchd LaunchAgents for the scheduled routines.

launchd rather than cron, for one specific reason: this Mac sleeps. With the lid
shut at 07:00 cron skips the job forever, while launchd's
``StartCalendarInterval`` fires on wake.

Plists are printed by default. ``~/Library/LaunchAgents/`` belongs to the user,
and four background jobs installed without being read first is not a thing this
tool does.
"""

from __future__ import annotations

import plistlib
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from onigiri import config

LABEL_PREFIX = "local.onigiri"

#: launchd numbers Sunday 0 through Saturday 6.
WEEKDAYS: tuple[int, ...] = (1, 2, 3, 4, 5)


@dataclass(frozen=True, slots=True)
class Agent:
    """One scheduled routine, as launchd will see it."""

    name: str
    args: tuple[str, ...]
    calendar: tuple[dict[str, int], ...] = ()
    keep_alive: bool = False

    @property
    def label(self) -> str:
        """The launchd label, which is also the plist filename stem."""
        return f"{LABEL_PREFIX}.{self.name}"


def _weekdays_at(hour: int, minute: int = 0) -> tuple[dict[str, int], ...]:
    return tuple({"Weekday": d, "Hour": hour, "Minute": minute} for d in WEEKDAYS)


AGENTS: tuple[Agent, ...] = (
    Agent("morning-brief", ("brief", "--publish", "--push"), _weekdays_at(7)),
    Agent("evening-digest", ("digest", "--publish", "--push"), _weekdays_at(18)),
    Agent("markdown-export", ("export", "--md", "--commit"),
          ({"Hour": 23, "Minute": 30},)),
    # The calendar is a server, not a schedule: Calendar.app polls it every five
    # minutes, so it has to be up rather than periodically run.
    Agent("calendar", ("serve-ics",), keep_alive=True),
)


def oni_path() -> Path:
    """Absolute path to the installed ``oni``.

    launchd sources no shell profile and runs with a minimal PATH, so a bare
    ``oni`` in ``ProgramArguments`` never resolves.

    Raises:
        FileNotFoundError: the executable is not installed anywhere findable.
    """
    found = shutil.which("oni")
    if found:
        return Path(found).resolve()
    beside = Path(sys.executable).parent / "oni"
    if beside.exists():
        return beside.resolve()
    raise FileNotFoundError(
        "cannot find the `oni` executable; install the package with `uv sync` first"
    )


def default_log_dir() -> Path:
    """Where agent stdout and stderr go."""
    return config.home() / "logs"


def default_target_dir() -> Path:
    """The user's LaunchAgents directory."""
    return Path.home() / "Library" / "LaunchAgents"


def plist(agent: Agent, *, executable: Path, log_dir: Path) -> bytes:
    """One agent as a launchd property list."""
    data: dict[str, object] = {
        "Label": agent.label,
        "ProgramArguments": [str(executable), *agent.args],
        # A scheduled job that also runs at load fires every time you log in.
        # A server has to run at load or it is not serving.
        "RunAtLoad": agent.keep_alive,
        "StandardOutPath": str(log_dir / f"{agent.name}.out.log"),
        "StandardErrorPath": str(log_dir / f"{agent.name}.err.log"),
    }
    if agent.calendar:
        data["StartCalendarInterval"] = [dict(entry) for entry in agent.calendar]
    if agent.keep_alive:
        data["KeepAlive"] = True
    return plistlib.dumps(data)


def install(
    *,
    executable: Path,
    log_dir: Path,
    target_dir: Path,
    write: bool = False,
    which: tuple[Agent, ...] = AGENTS,
) -> list[tuple[Path, bytes]]:
    """Render every agent, and write them only when asked.

    Args:
        executable: Absolute path to ``oni``. See :func:`oni_path`.
        log_dir: Destination for StandardOutPath and StandardErrorPath.
        target_dir: Where the plists go, usually ``~/Library/LaunchAgents``.
        write: Actually write. False renders and returns without touching disk.
        which: Agents to render. Defaults to all of them.

    Returns:
        ``(path, contents)`` for every agent, whether or not it was written.
    """
    planned = [
        (target_dir / f"{agent.label}.plist",
         plist(agent, executable=executable, log_dir=log_dir))
        for agent in which
    ]
    if write:
        target_dir.mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)
        for path, data in planned:
            path.write_bytes(data)
    return planned
