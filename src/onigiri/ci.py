"""Learning test results from GitHub Actions — pull, never push.

Actions cannot reach this machine, and giving it a way to would mean a public
endpoint, an auth story, and a secret in CI: a permanent attack surface bolted
onto a single-user local tool. So the direction is inverted. Onigiri shells out
to the `gh` binary the user has already authenticated, downloads the run's
JUnit XML artifact, and maps per-test node ids onto ``item.test_target``.

Per-test is the load-bearing detail: a suite-level result could only flip a
whole project green, which is exactly the coarse signal the test gate exists to
replace. The managed repo must therefore upload a JUnit artifact — see spec §13.

`gh` is an external binary, not a dependency. Its absence is an error message.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from onigiri import items
from onigiri.models import Repo
from onigiri.runner import TestRun

ARTIFACT_NAME = "junit"
GH_TIMEOUT = 120  # seconds; a download of a few hundred KB over the network


class CIError(Exception):
    """`gh` is unavailable, the run has no artifact, or the XML is unusable."""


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


def _node_ids(case: ET.Element) -> list[str]:
    """Every node id form this testcase could plausibly be referred to by.

    Reporters disagree: pytest sets ``file``, vitest and jest do not; pytest
    puts a class in ``classname`` for class-based tests. Emitting every form and
    matching on any of them beats guessing one canonical shape per stack.
    """
    name = case.get("name", "")
    if not name:
        return []
    file = case.get("file")
    classname = case.get("classname", "")
    ids: list[str] = []
    if file:
        ids.append(f"{file}::{name}")
        cls = classname.rsplit(".", 1)[-1] if classname else ""
        if cls and cls != Path(file).stem:
            ids.append(f"{file}::{cls}::{name}")
    if classname:
        ids.append(f"{classname}::{name}")
    ids.append(name)
    return ids


def parse_junit(paths: Iterable[Path]) -> dict[str, str]:
    """Map node ids to ``'green'`` or ``'red'``.

    A ``<failure>`` or ``<error>`` child is red; anything else that ran is
    green. ``<skipped>`` tests are omitted entirely — a skip is not evidence
    either way, and recording one as green would open the Done gate on a test
    that never executed.

    When two testcases collapse onto the same id — an ambiguous bare name from
    two files — red wins. Fail safe.

    Raises:
        CIError: no files were given, or one is not valid XML.
    """
    files = list(paths)
    if not files:
        raise CIError("no JUnit XML files to parse")

    results: dict[str, str] = {}
    for path in files:
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            raise CIError(f"{path} is not valid XML: {exc}") from exc
        for case in root.iter("testcase"):
            if case.find("skipped") is not None:
                continue
            failed = case.find("failure") is not None or case.find("error") is not None
            status = "red" if failed else "green"
            for node_id in _node_ids(case):
                if results.get(node_id) == "red":
                    continue  # red already recorded for this id; never downgrade
                results[node_id] = status
    return results


def _targeted_items(
    conn: sqlite3.Connection, repo: Repo
) -> list[tuple[str, str, str]]:
    """``(key, test_target, test_status)`` for every item this repo owns.

    Ownership is the same rule :func:`repos.repo_for_item` uses: the item itself
    is attached, or an ancestor on its materialized path is.
    """
    rows = conn.execute(
        "SELECT i.key, i.test_target, i.test_status FROM item i"
        " WHERE i.test_target IS NOT NULL"
        "   AND (i.repo_id = :rid"
        "        OR EXISTS (SELECT 1 FROM item a WHERE a.repo_id = :rid"
        "                   AND (i.path = a.path OR i.path LIKE a.path || '/%')))"
        " ORDER BY i.key",
        {"rid": repo.id},
    ).fetchall()
    return [(r["key"], r["test_target"], r["test_status"]) for r in rows]


def sync(
    conn: sqlite3.Connection,
    repo: Repo,
    *,
    branch: str | None = None,
    artifact: str = ARTIFACT_NAME,
    actor: str = "ci",
    at: str | None = None,
) -> list[tuple[str, str]]:
    """Pull the latest CI run's results onto this repo's items.

    Returns:
        ``(item key, new status)`` for every item whose target appeared in the
        report. Items with no target, no match, or another repo are untouched.

    Raises:
        CIError: any step of the `gh` or XML path failed.
    """
    run_id = latest_run_id(repo, branch=branch)
    with tempfile.TemporaryDirectory(prefix="onigiri-ci-") as tmp:
        paths = download_artifact(repo, run_id, Path(tmp), name=artifact)
        results = parse_junit(paths)

    updated: list[tuple[str, str]] = []
    for key, target, _current in _targeted_items(conn, repo):
        status = results.get(target)
        if status is None:
            continue
        # A synthetic TestRun so record_test_result stays the single writer of
        # test_status. No local process ran, hence the empty argv and None code.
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
            ),
            actor=actor,
            at=at,
        )
        updated.append((key, status))
    return updated
