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

import re
from pathlib import Path

MAX_TARGET_LEN = 512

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
