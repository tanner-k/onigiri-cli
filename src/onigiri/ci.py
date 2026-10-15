"""Learning test results from GitHub Actions — pull, never push.

Actions cannot reach this machine, and giving it a way to would mean a public
endpoint, an auth story, and a secret in CI: a permanent attack surface bolted
onto a single-user local tool. So the direction is inverted. Onigiri shells out
to the `gh` binary the user has already authenticated, downloads the run's
JUnit XML artifact, and maps per-test node ids onto ``item.test_target``.

Per-test is the load-bearing detail: a suite-level result could only flip a
whole project green, which is exactly the coarse signal the test gate exists to
replace. The managed repo must therefore upload a JUnit artifact — see
``docs/spec.md`` §13.

`gh` is an external binary, not a dependency. Its absence is an error message.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from onigiri import items, junit
from onigiri.models import Repo
from onigiri.runner import TestRun

ARTIFACT_NAME = "junit"
GH_TIMEOUT = 120  # seconds; a download of a few hundred KB over the network


class CIError(junit.JUnitError):
    """`gh` is unavailable, the run has no artifact, or the XML is unusable.

    A subclass of :class:`~onigiri.junit.JUnitError` so one ``except`` clause
    covers both halves of ``sync``: the `gh` boundary and the report it hands
    back. Catch the parent to catch everything this module can raise.
    """


@dataclass(frozen=True, slots=True)
class CIRun:
    id: str
    head_sha: str | None
    started_at: str | None
    finished_at: str | None
    url: str | None


def _gh(repo: Repo, args: list[str]) -> str:
    """Run a `gh` subcommand inside the repo and return its stdout.

    Raises:
        CIError: `gh` is not installed, timed out, or exited non-zero.
    """
    argv = ["gh", *args]
    try:
        done = subprocess.run(
            argv,
            cwd=repo.path,
            shell=False,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
        )
    except FileNotFoundError:
        raise CIError(
            "`gh` is not on PATH; install the GitHub CLI (https://cli.github.com)"
            " or skip sync-ci — Onigiri works without it"
        ) from None
    except subprocess.TimeoutExpired:
        raise CIError(f"`{' '.join(argv)}` timed out after {GH_TIMEOUT}s") from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip() or f"exit {done.returncode}"
        raise CIError(f"`{' '.join(argv)}` failed in {repo.identity}: {detail}")
    return done.stdout


def latest_run_id(repo: Repo, *, branch: str | None = None) -> str:
    """The most recent workflow run's database id.

    Raises:
        CIError: `gh` failed, or the repo has no workflow runs.
    """
    args = ["run", "list", "--limit", "1", "--json", "databaseId"]
    if branch:
        args += ["--branch", branch]
    out = _gh(repo, args)
    try:
        runs = json.loads(out or "[]")
    except json.JSONDecodeError as exc:
        raise CIError(
            f"`gh run list` returned unreadable JSON for {repo.identity}: {exc}"
        ) from exc
    if not runs:
        where = f" on branch {branch}" if branch else ""
        raise CIError(f"no workflow runs for {repo.identity}{where}")
    return str(runs[0]["databaseId"])


def run_metadata(repo: Repo, run_id: str) -> CIRun:
    """Read the immutable provenance published by one GitHub Actions run."""
    out = _gh(
        repo,
        ["run", "view", run_id, "--json", "databaseId,headSha,startedAt,updatedAt,url"],
    )
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        raise CIError(f"`gh run view` returned unreadable JSON for {repo.identity}: {exc}") from exc
    if not isinstance(data, dict):
        raise CIError(f"`gh run view` returned an unexpected value for {repo.identity}")
    def optional(name: str) -> str | None:
        value = data.get(name)
        return value if isinstance(value, str) and value else None
    return CIRun(
        id=str(data.get("databaseId", run_id)), head_sha=optional("headSha"),
        started_at=optional("startedAt"), finished_at=optional("updatedAt"),
        url=optional("url"),
    )


def download_artifact(
    repo: Repo, run_id: str, dest: Path, *, name: str = ARTIFACT_NAME
) -> list[Path]:
    """Download one named artifact and return the XML files inside it.

    Raises:
        CIError: the run has no such artifact, or the artifact holds no XML.
    """
    dest.mkdir(parents=True, exist_ok=True)
    try:
        _gh(repo, ["run", "download", run_id, "--name", name, "--dir", str(dest)])
    except CIError as exc:
        raise CIError(
            f"could not download artifact {name!r} from run {run_id} of"
            f" {repo.identity}: {exc}. The repo's CI must upload a JUnit XML"
            f" artifact named {name!r} (pytest: --junitxml; vitest/jest: a JUnit"
            f" reporter) — see the spec's §13."
        ) from exc
    found = sorted(dest.rglob("*.xml"))
    if not found:
        raise CIError(
            f"artifact {name!r} from run {run_id} of {repo.identity} contains"
            f" no .xml file"
        )
    return found


def _targeted_items(
    conn: sqlite3.Connection, repo: Repo
) -> list[tuple[str, str, str, int]]:
    """``(key, test_target, test_status, revision)`` for every item this repo owns.

    Ownership is the same rule :func:`repos.repo_for_item` uses: the item itself
    is attached, or an ancestor on its materialized path is.
    """
    rows = conn.execute(
        "SELECT i.key, i.test_target, i.test_status, i.revision FROM item i"
        " WHERE i.test_target IS NOT NULL"
        "   AND (i.repo_id = :rid"
        "        OR EXISTS (SELECT 1 FROM item a WHERE a.repo_id = :rid"
        "                   AND (i.path = a.path OR i.path LIKE a.path || '/%')))"
        " ORDER BY i.key",
        {"rid": repo.id},
    ).fetchall()
    return [(r["key"], r["test_target"], r["test_status"], r["revision"]) for r in rows]


@dataclass(frozen=True)
class SyncResult:
    """Outcome of :func:`sync`: what landed and what was refused, per item."""

    updated: list[tuple[str, str]]
    rejected: list[tuple[str, str]]


def sync(
    conn: sqlite3.Connection,
    repo: Repo,
    *,
    branch: str | None = None,
    artifact: str = ARTIFACT_NAME,
    actor: str = "ci",
    at: str | None = None,
) -> SyncResult:
    """Pull the latest CI run's results onto this repo's items.

    Each item commits independently. A claimed or concurrently edited item is
    rejected and reported; the remaining eligible items still run.

    Returns:
        A :class:`SyncResult`: ``updated`` holds ``(item key, new status)`` for
        every item recorded, ``rejected`` holds ``(item key, reason)`` for every
        matched item that was refused. Items with no target, no match, or
        another repo are untouched.

    Raises:
        junit.JUnitError: any step of the `gh` or XML path failed. `gh` failures
            are the :class:`CIError` subclass.
    """
    # This is the observation that the downloaded CI result is allowed to
    # describe. Do not refresh it after network I/O: a concurrent edit must
    # reject persistence rather than silently attach the old result to new work.
    targets = _targeted_items(conn, repo)
    run_id = latest_run_id(repo, branch=branch)
    run = run_metadata(repo, run_id)
    with tempfile.TemporaryDirectory(prefix="onigiri-ci-") as tmp:
        paths = download_artifact(repo, run_id, Path(tmp), name=artifact)
        results = junit.parse_junit(paths)

    updated: list[tuple[str, str]] = []
    rejected: list[tuple[str, str]] = []
    for key, target, _current, observed_revision in targets:
        status = junit.lookup(results, target)
        if status is None:
            continue
        # A synthetic TestRun so record_test_result stays the single writer of
        # test_status. No local process ran, hence the empty argv and None code.
        try:
            items.record_test_result(
                conn,
                key,
                TestRun(
                    status=status,
                    argv=(),
                    returncode=None,
                    stdout="",
                    stderr=f"from GitHub Actions run {run_id}",
                    timed_out=False,
                    duration_s=0.0,
                    started_at=run.started_at,
                    finished_at=run.finished_at,
                ),
                actor=actor,
                expected_revision=observed_revision,
                evidence={
                    "source": "ci", "outcome": status, "target": target,
                    "argv": None, "started_at": run.started_at, "finished_at": run.finished_at,
                    "duration_s": None, "repository": repo.identity, "worktree": None,
                    "commit": run.head_sha, "dirty": None,
                    "source_fingerprint_before": None, "source_fingerprint_after": None,
                    "reason": None, "ci_run_url": run.url, "ci_run_id": run.id,
                },
                at=at,
            )
            updated.append((key, status))
        except (items.ClaimError, items.RevisionConflict) as exc:
            rejected.append((key, str(exc)))
    return SyncResult(updated=updated, rejected=rejected)
