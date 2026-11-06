"""``oni orient``: the repo's Onigiri context, for Claude Code and Codex hooks.

Routed store-free in ``main``: orient opens the store itself, read-only with a
short busy timeout, and never creates or migrates it. Every outcome exits 0 —
a hook that fails must leave the session exactly as it was.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from onigiri import orient
from onigiri.cli.common import _emit


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    o = sub.add_parser("orient", parents=[common],
                       help="the repo's Onigiri context, for agent session hooks")
    o.add_argument("--cwd", type=Path, help="folder to orient in (default: the current directory)")
    mode = o.add_mutually_exclusive_group()
    mode.add_argument("--prompt", help="recall the repo's records matching this text")
    mode.add_argument("--hook", action="store_true",
                      help="read a Claude Code or Codex hook's JSON on stdin; answer in kind")
    o.add_argument("--host", choices=sorted(orient.HOSTS), default="claude",
                   help="the agent host running the hook; sets the logged actor (default: claude)")
    o.set_defaults(func=_orient)


def _warn(message: object) -> None:
    """One stderr line, which neither host injects into the session."""
    print("warning: oni orient: " + " ".join(str(message).split()), file=sys.stderr)


def _orient(args: argparse.Namespace) -> int:
    try:
        if args.hook:
            _hook(args.host)
        else:
            found = orient.orient(args.cwd or Path.cwd(), args.prompt)
            if found is not None and found.text:
                _emit({"projects": list(found.returned), "text": found.text}, args.json,
                      found.text)
    except Exception as exc:  # a broken store or input must never fail the session
        _warn(exc)
    return 0


def _hook(host: str) -> None:
    outcome = orient.handle_hook(sys.stdin.buffer.read(orient.MAX_HOOK_INPUT + 1), host)
    if outcome is None:
        return
    if outcome.orientation.text:
        # Printed and flushed before logging: a locked store costs the log, never the context.
        print(orient.envelope(outcome), flush=True)
    try:
        orient.log_uses(outcome, actor=orient.HOSTS[host])
    except (sqlite3.Error, OSError, ValueError) as exc:
        _warn(f"hook use not logged: {exc}")
