"""``oni test``, ``oni repo`` and ``oni sync-ci``: run tests, register repos, pull CI results."""

from __future__ import annotations

import argparse
import shlex
import sqlite3
import sys

from onigiri import ci, repos, runner
from onigiri import items as items_mod
from onigiri.cli.common import _d, _emit, _emit_error
from onigiri.models import Repo


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    te = sub.add_parser("test", parents=[common], help="run one item's test and record the result")
    te.add_argument("key")
    te.add_argument("--repo", help="override the repo resolved from the item")
    te.add_argument("--expected-revision", type=int, required=True)
    te.add_argument("--session")
    te.add_argument("--claim-token")
    te.add_argument("--override-claim", action="store_true")
    te.add_argument("--reason")
    te.add_argument("--not-applicable", action="store_true",
                    help="record that this item has no applicable test (requires --reason)")
    te.set_defaults(func=_test)

    repo = sub.add_parser("repo", parents=[common], help="managed repositories")
    repo_sub = repo.add_subparsers(dest="sub", required=True)
    ra = repo_sub.add_parser("add", parents=[common], help="register a repo")
    ra.add_argument("path")
    repo_sub.add_parser("ls", parents=[common], help="list registered repos")
    for leaf in repo_sub.choices.values():
        leaf.set_defaults(func=_repo)

    sc = sub.add_parser("sync-ci", parents=[common], help="pull the latest CI results onto items")
    sc.add_argument("repo", help="repo identity, path, directory name, or item key")
    sc.add_argument("--branch", help="restrict to the latest run on this branch")
    sc.add_argument("--artifact", default=ci.ARTIFACT_NAME,
                    help=f"JUnit artifact name (default: {ci.ARTIFACT_NAME})")
    sc.set_defaults(func=_sync_ci)


def _repo_line(r: Repo) -> str:
    return f"{r.id:<4} {r.identity:<50} {r.path}"


def _test(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    it = items_mod.require_item(conn, args.key)
    if args.not_applicable:
        applicable_repo = repos.require_repo(conn, args.repo) if args.repo else repos.repo_for_item(conn, it.key)
        outcome = runner.TestRun(
            status="none", argv=(), returncode=None, stdout="", stderr="",
            timed_out=False, duration_s=0.0, reason=args.reason,
        )
        evidence = {
            "source": "not_applicable", "outcome": "not_applicable",
            "target": it.test_target, "argv": None, "started_at": None,
            "finished_at": None, "duration_s": None,
            "repository": applicable_repo.identity if applicable_repo else None,
            "worktree": None, "commit": None, "dirty": None,
            "source_fingerprint_before": None, "source_fingerprint_after": None,
            "reason": args.reason, "ci_run_url": None, "ci_run_id": None,
        }
        it = items_mod.record_test_result(
            conn, it.key, outcome, actor=args.actor,
            expected_revision=args.expected_revision, session=args.session,
            claim_token=args.claim_token, override_claim=args.override_claim,
            reason=args.reason, evidence=evidence,
        )
        _emit({"item": _d(it), "run": _d(outcome)}, j, f"not applicable  {it.key}")
        return 0
    if not it.test_target:
        _emit_error(
            f"{it.key} has no test target;"
            f" set one with `oni set {it.key} --test-target ...`", j
        )
        return 2
    repo = repos.require_repo(conn, args.repo or it.key)
    cfg = repos.load_config(repo)
    template = repos.require_command(repo, cfg, "test")
    before_source = runner.capture_source_identity(repo.path)
    outcome = runner.run_test(
        repo.path, template, it.test_target, timeout=cfg.timeout
    )
    after_source = runner.capture_source_identity(repo.path)
    evidence = {
        "source": "local", "outcome": outcome.status, "target": it.test_target,
        "argv": list(outcome.argv), "started_at": outcome.started_at,
        "finished_at": outcome.finished_at, "duration_s": outcome.duration_s,
        "repository": repo.identity, "worktree": before_source["worktree"],
        "commit": before_source["commit"],
        "dirty": (None if before_source["dirty"] is None or after_source["dirty"] is None
                  else bool(before_source["dirty"] or after_source["dirty"])),
        "source_fingerprint_before": before_source["fingerprint"],
        "source_fingerprint_after": after_source["fingerprint"],
        "reason": outcome.reason, "ci_run_url": None, "ci_run_id": None,
    }
    it = items_mod.record_test_result(
        conn, it.key, outcome, actor=args.actor,
        expected_revision=args.expected_revision, session=args.session,
        claim_token=args.claim_token, override_claim=args.override_claim,
        reason=args.reason, evidence=evidence,
    )
    _emit(
        {"item": _d(it), "run": _d(outcome)},
        j,
        f"{outcome.status}  {it.key}  {shlex.join(outcome.argv)}"
        f"  ({outcome.duration_s:.1f}s)",
    )
    if outcome.status != "green":
        if outcome.reason:
            # Why it is red when the exit code says otherwise. First,
            # because it is the part the suite output cannot explain.
            print(f"error: {outcome.reason}", file=sys.stderr)
        tail = (outcome.stderr or outcome.stdout).strip()
        if tail:
            print(tail[-2000:], file=sys.stderr)
        # 1, not 2: the command worked, the test did not. A pre-push
        # hook wants to distinguish "failing" from "misconfigured".
        return 1
    return 0


def _repo(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.sub == "add":
        r = repos.add_repo(conn, args.path)
        _emit(_d(r), j, _repo_line(r))
    else:
        found = repos.list_repos(conn)
        _emit(_d(found), j, "\n".join(_repo_line(r) for r in found))
    return 0


def _sync_ci(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    target_repo = repos.require_repo(conn, args.repo)
    result = ci.sync(
        conn, target_repo, branch=args.branch, artifact=args.artifact,
        actor="ci",
    )
    human = [f"{s:<6} {k}" for k, s in result.updated]
    human += [f"reject {k}: {why}" for k, why in result.rejected]
    _emit(
        {
            "updated": [{"key": k, "test_status": s} for k, s in result.updated],
            "rejected": [{"key": k, "error": why} for k, why in result.rejected],
        },
        j,
        "\n".join(human) or "nothing matched",
    )
    # 1, not 2: the command ran, but some CI evidence did not land.
    return 1 if result.rejected else 0
