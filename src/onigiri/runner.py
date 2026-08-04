"""Running one test, safely.

The trust boundary of this whole product lives in this file.

    The command comes from `.onigiri.toml`, which is git-tracked and reviewed.
    The target comes from `item.test_target`, which an LLM can write.

The two meet exactly once, in :func:`build_argv`, which substitutes the target
as a single already-split argv element. The target is never concatenated into a
string, never re-split, and never sees a shell. A target containing `;` is
rejected at write time by :func:`validate_target`; if one reaches the runner
anyway it is one inert argument that the test binary will merely fail to find.

This module imports only stdlib, so :mod:`onigiri.items` can import it for
write-time validation without an import cycle.
"""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

MAX_TARGET_LEN = 512
MAX_OUTPUT = 20000  # characters kept from each of stdout and stderr
TARGET_SLOT = "{target}"

# An allowlist, not a denylist. A denylist is a list of the attacks someone
# thought of; this is a list of what a test node id actually needs.
#   letters digits _ . / : -   pytest and vitest node ids
#   [ ]                        pytest parametrize ids: test_x[case-1]
#   space                      jest -t "renders the login form"
# Everything else — ; & | $ ` ( ) < > " ' \ * ? ~ # ! { } newline, NUL — is out.
#
# \A and \Z, never ^ and $: `$` also matches immediately before a trailing
# newline, so `^...$` would accept "test_x\n" — a target with a newline in it.
_TARGET_RE = re.compile(r"\A[A-Za-z0-9_./:\-\[\] ]+\Z")


class TargetError(ValueError):
    """A test target is unsafe or malformed. Never store one of these."""


def validate_target(target: str, repo_path: Path | str | None = None) -> str:
    """Check a test target before it is persisted or executed.

    Three independent checks, all of which must pass:

    1. **Character allowlist.** No shell metacharacter can survive, so even a
       future caller that gets `shell=False` wrong cannot be made to chain.
    2. **No ``..`` path segment.** Checked per segment, so ``a..b`` — a legal
       filename — is allowed while ``a/../b`` is not.
    3. **Containment.** With ``repo_path`` given, the file portion (everything
       before the first ``::``) must resolve inside the repo. ``resolve()``
       follows symlinks, so a symlink pointing out is caught too.

    Args:
        target: The candidate target, e.g. ``tests/test_auth.py::test_login``.
        repo_path: The repo root. When None only checks 1 and 2 run — used for
            items that have no repo attached yet.

    Returns:
        ``target`` unchanged, so callers can write ``x = validate_target(x)``.

    Raises:
        TargetError: any check fails. The message says which one and why.
    """
    if not isinstance(target, str):
        raise TargetError(f"test target must be a string, got {type(target).__name__}")
    if not target.strip():
        raise TargetError("test target is empty")
    if len(target) > MAX_TARGET_LEN:
        raise TargetError(
            f"test target is too long ({len(target)} > {MAX_TARGET_LEN} characters)"
        )
    if not _TARGET_RE.match(target):
        bad = sorted({c for c in target if not _TARGET_RE.match(c)})
        shown = ", ".join(repr(c) for c in bad)
        raise TargetError(
            f"test target {target!r} contains a shell metacharacter or control"
            f" character ({shown}); node ids may use letters, digits, and _./:-[] only"
        )

    file_part = target.split("::", 1)[0].strip()
    if not file_part:
        raise TargetError(f"test target {target!r} has no file portion before '::'")
    if ".." in file_part.split("/"):
        raise TargetError(f"test target {target!r} contains a '..' path segment")

    if repo_path is None:
        return target

    root = Path(repo_path).resolve()
    resolved = (root / file_part).resolve()
    # `root / "/etc/passwd"` is `/etc/passwd` — pathlib discards the left side
    # for an absolute right side, so this one check covers absolute paths too.
    if not resolved.is_relative_to(root):
        raise TargetError(
            f"test target {target!r} resolves to {resolved}, outside the repo at {root}"
        )
    return target


class CommandError(ValueError):
    """A command template from ``.onigiri.toml`` cannot be turned into an argv."""


@dataclass(frozen=True, slots=True)
class TestRun:
    """The outcome of one test execution. Nothing here is persisted directly;
    :func:`onigiri.items.record_test_result` decides what reaches the database.
    """

    status: str  # 'green' | 'red'
    argv: tuple[str, ...]
    returncode: int | None  # None when the process was killed or never started
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float


def build_argv(template: str, target: str) -> list[str]:
    """Turn a reviewed command template plus an untrusted target into an argv.

    The template is split with :func:`shlex.split`; the ``{target}`` **element**
    is then replaced with the literal target string. The target is substituted,
    never parsed — so a target containing ``;``, ``$()``, or spaces becomes one
    argv element that the test binary will simply fail to resolve.

    Raises:
        CommandError: the template is empty, unparseable, or has no standalone
            ``{target}`` element.
    """
    if not template.strip():
        raise CommandError("command template is empty")
    try:
        parts = shlex.split(template)
    except ValueError as exc:
        raise CommandError(
            f"command template {template!r} could not be parsed: {exc}"
        ) from exc
    if not parts:
        raise CommandError(f"command template {template!r} is empty after parsing")
    if TARGET_SLOT not in parts:
        embedded = (
            " (found it inside another argument — it must stand alone)"
            if any(TARGET_SLOT in p for p in parts)
            else ""
        )
        raise CommandError(
            f"command template {template!r} has no standalone {TARGET_SLOT}"
            f" element{embedded};"
            f" Onigiri substitutes an argv element, it does not interpolate strings"
        )
    return [target if p == TARGET_SLOT else p for p in parts]


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    return text[:MAX_OUTPUT] + f"\n... [{len(text) - MAX_OUTPUT} more characters]"


def _kill_group(proc: subprocess.Popen[str]) -> None:
    """Kill the whole process group, not just the direct child.

    `uv run pytest` is two processes deep; killing only the child leaves the
    grandchild holding the pipe, and the follow-up communicate() then blocks
    forever. start_new_session put the child in its own group so this is safe.
    """
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, AttributeError, OSError):
        proc.kill()


def run_test(
    repo_path: Path | str, template: str, target: str, *, timeout: int
) -> TestRun:
    """Run one test and report green or red. Never raises for a test failure.

    Exit 0 is green; any other exit, a timeout, and a missing binary are all red.
    A timeout is red *and* observable via ``timed_out`` so the caller can record
    a distinct event.

    Raises:
        CommandError: the template cannot be turned into an argv. This is a
            configuration bug, not a test result, so it is not reported as red.
    """
    argv = build_argv(template, target)
    started = time.monotonic()
    try:
        # Popen rather than subprocess.run: run()'s timeout kills only the direct
        # child, and its internal communicate() then waits on a grandchild that
        # still holds the pipe. Own session + killpg is the version that returns.
        proc = subprocess.Popen(
            argv,
            cwd=str(repo_path),
            shell=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        return TestRun(
            status="red",
            argv=tuple(argv),
            returncode=None,
            stdout="",
            stderr=f"could not run {argv[0]!r} in {repo_path}: {exc}",
            timed_out=False,
            duration_s=time.monotonic() - started,
        )

    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(proc)
        out, err = proc.communicate()
        err = f"{err}\ntimed out after {timeout}s and was killed"

    duration = time.monotonic() - started
    code = None if timed_out else proc.returncode
    return TestRun(
        status="green" if code == 0 else "red",
        argv=tuple(argv),
        returncode=code,
        stdout=_clip(out or ""),
        stderr=_clip(err or ""),
        timed_out=timed_out,
        duration_s=duration,
    )
