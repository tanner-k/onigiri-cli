"""Running one test, safely, and believing the report rather than the exit code.

The trust boundary of this whole product lives in this file.

    The command comes from `.onigiri.toml`, which is git-tracked and reviewed.
    The target comes from `item.test_target`, which an LLM can write.

The two meet exactly once, in :func:`build_argv`. There are two substitution
slots and they are deliberately not equals:

``{target}``
    Untrusted — an agent parsing a voice memo can write it. It stays a
    **standalone token**, replaced by swapping one element after
    :func:`shlex.split`, never re-split and never concatenated into a string. A
    target containing ``;`` is rejected at write time by :func:`validate_target`;
    if one reaches here anyway it is one inert argument the test binary will
    merely fail to resolve.

``{report}``
    Trusted — a temp path Onigiri generates for itself, one run at a time. It
    never comes from the database, so it **may** be interpolated inside a larger
    argument: ``--junitxml={report}`` is the normal spelling.

**Exit 0 is not proof a test passed.** Verified empirically: `go test -run`,
`jest -t` and `cargo test` all exit 0 having matched nothing, so a stale or
mistyped target would mark a task green having executed nothing — silently
defeating the Done gate, which is worse than having no gate. Pattern-based
selectors (`-run`, `-t`) also *over*-match.

So the verdict comes from the target's own testcase in the JUnit report the
command wrote. Reading our specific result fixes both directions at once: extra
tests matched by an over-broad pattern are ignored, and a failing sibling cannot
false-red us through the process exit code. Absent, skipped, or no report at all
are each red with a reason. The exit code is still captured, for the event
record and for diagnostics only.

A template with no ``{report}`` slot — `collect`, which is a dry run with no
report to read — keeps the old exit-code verdict.

This module imports only stdlib and :mod:`onigiri.junit`, which is itself
stdlib-only, so :mod:`onigiri.items` can import it for write-time validation
without an import cycle.
"""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from onigiri import junit

MAX_TARGET_LEN = 512
MAX_OUTPUT = 20000  # characters kept from each of stdout and stderr
TARGET_SLOT = "{target}"
REPORT_SLOT = "{report}"
REPORT_NAME = "report.xml"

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
    # Kept for the event record and diagnostics, never as the verdict.
    returncode: int | None  # None when the process was killed or never started
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float
    # Why the verdict is not simply "the process exited N" — a missing report, a
    # target that matched nothing, a timeout. None for an ordinary pass or fail.
    reason: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


def _git_bytes(repo_path: Path, args: list[str]) -> bytes | None:
    try:
        done = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(repo_path), *args], shell=False,
            capture_output=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _paths_digest(repo_path: Path, paths: bytes) -> str | None:
    digest = sha256()
    try:
        for raw_path in sorted(path for path in paths.split(b"\0") if path):
            rel = Path(os.fsdecode(raw_path))
            path = repo_path / rel
            digest.update(raw_path + b"\0")
            try:
                stat = path.lstat()
            except FileNotFoundError:
                digest.update(b"missing\0")
                continue
            if path.is_symlink():
                digest.update(b"symlink\0" + os.fsencode(os.readlink(path)))
            elif path.is_file():
                digest.update(b"file\0" + path.read_bytes())
            else:
                digest.update(f"other:{stat.st_mode}\0".encode())
    except OSError:
        return None
    return digest.hexdigest()


def capture_source_identity(repo_path: Path | str) -> dict[str, object | None]:
    """Return the local source identity needed to qualify one test result.

    Git is optional for managed repositories. When it is unavailable, facts that
    cannot be observed are deliberately ``None`` rather than a synthetic clean
    state. The fingerprint covers the index plus every tracked and nonignored
    untracked file's contents, including missing tracked files.
    """
    root = Path(repo_path).resolve()
    status = _git_bytes(root, ["status", "--porcelain=v1", "-z"])
    head = _git_bytes(root, ["rev-parse", "HEAD"])
    index_path = _git_bytes(root, ["rev-parse", "--git-path", "index"])
    tracked = _git_bytes(root, ["ls-files", "-z"])
    untracked = _git_bytes(root, ["ls-files", "--others", "--exclude-standard", "-z"])
    if head is None or status is None or index_path is None or tracked is None or untracked is None:
        return {"worktree": str(root), "commit": None, "dirty": None, "fingerprint": None}
    try:
        index = Path(os.fsdecode(index_path).strip())
        if not index.is_absolute():
            index = root / index
        index_digest = sha256(index.read_bytes()).hexdigest()
    except OSError:
        return {"worktree": str(root), "commit": None, "dirty": None, "fingerprint": None}
    tracked_digest = _paths_digest(root, tracked)
    untracked_digest = _paths_digest(root, untracked)
    if tracked_digest is None or untracked_digest is None:
        return {"worktree": str(root), "commit": None, "dirty": None, "fingerprint": None}
    digest = sha256()
    for value in (head, status, index_digest.encode(), tracked_digest.encode(), untracked_digest.encode()):
        digest.update(value + b"\0")
    return {
        "worktree": str(root),
        "commit": (head.decode().strip() if head is not None else None),
        "dirty": bool(status),
        "fingerprint": digest.hexdigest(),
    }


def build_argv(template: str, target: str, report: Path | str | None = None) -> list[str]:
    """Turn a reviewed command template plus an untrusted target into an argv.

    The template is split with :func:`shlex.split`. The ``{target}`` **element**
    is then replaced wholesale with the literal target string: substituted,
    never parsed, so a target containing ``;``, ``$()``, or spaces becomes one
    argv element the test binary will simply fail to resolve.

    ``{report}`` is a path this module generated, so it is interpolated into
    whatever element contains it — never into the target element, which is
    swapped in afterwards and is therefore untouchable. With ``report=None``
    (no report wanted) the slot is left standing as a literal.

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
    if report is None:
        return [target if p == TARGET_SLOT else p for p in parts]
    return [
        target if p == TARGET_SLOT else p.replace(REPORT_SLOT, str(report))
        for p in parts
    ]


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

    When ``template`` contains ``{report}`` — which :func:`repos.load_config`
    requires of every ``test`` command — the verdict is read from the target's
    own testcase in the JUnit report the command wrote, and the exit code is
    only recorded. A missing report, an unreadable one, a target that matched no
    executed testcase, and a timeout are each red with a ``reason``.

    Without a ``{report}`` slot there is no report to read, so the exit code is
    the verdict. That is the ``collect`` dry-run path.

    Raises:
        CommandError: the template cannot be turned into an argv. This is a
            configuration bug, not a test result, so it is not reported as red.
    """
    if REPORT_SLOT not in template:
        return _execute(repo_path, template, target, None, timeout=timeout)
    # The report belongs to Onigiri, not to the repo: a managed repo never gets
    # written into, and two concurrent runs cannot read each other's verdict.
    with tempfile.TemporaryDirectory(prefix="onigiri-run-") as tmp:
        report = Path(tmp) / REPORT_NAME
        run = _execute(repo_path, template, target, report, timeout=timeout)
        return _verdict_from_report(run, report, target)


def _verdict_from_report(run: TestRun, report: Path, target: str) -> TestRun:
    """Replace an exit-code verdict with the one the JUnit report supports."""
    if run.timed_out:
        return replace(
            run, status="red", reason=f"timed out after {run.duration_s:.0f}s and was killed"
        )
    if run.returncode is None:
        return run  # never started; stderr already says why, and it is red
    if not report.exists():
        return replace(
            run,
            status="red",
            reason=(
                f"the test command exited {run.returncode} but wrote no JUnit report;"
                f" an exit code alone is not evidence the test ran, so"
                f" [commands].test must pass {REPORT_SLOT} to a JUnit reporter"
            ),
        )
    try:
        results = junit.parse_junit([report])
    except junit.JUnitError as exc:
        return replace(run, status="red", reason=f"unusable JUnit report: {exc}")

    status = junit.lookup(results, target)
    if status is None:
        return replace(
            run,
            status="red",
            reason=(
                f"{target!r} matched no executed test in the JUnit report"
                f" (the command exited {run.returncode}); the target is stale,"
                f" mistyped, or the test was skipped"
            ),
        )
    return replace(run, status=status)


def _execute(
    repo_path: Path | str,
    template: str,
    target: str,
    report: Path | None,
    *,
    timeout: int,
) -> TestRun:
    """Run the command and score it by exit code. The raw half of :func:`run_test`."""
    argv = build_argv(template, target, report)
    started = time.monotonic()
    started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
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
            started_at=started_at,
            finished_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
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
        started_at=started_at,
        finished_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )
