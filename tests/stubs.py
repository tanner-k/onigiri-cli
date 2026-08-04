"""Fake test commands that fabricate a JUnit report.

The runner's verdict now comes from the report, so a stub has to produce one.
These build a `[commands].test` template that writes whatever XML the test
wants and exits with whatever code the test wants — which is the point: the two
are deliberately decoupled, and a stub that exits 0 while writing nothing is
exactly the `go test -run` / `jest -t` false-green this whole change is about.
"""

from __future__ import annotations

import json
import shlex
import sys

PY = shlex.quote(sys.executable)


def one_case(name: str, *, failed: bool = False) -> str:
    """A minimal JUnit document holding a single testcase called ``name``."""
    inner = '<failure message="nope"/>' if failed else ""
    return (
        '<testsuites><testsuite name="stub">'
        f'<testcase classname="stub" name="{name}">{inner}</testcase>'
        "</testsuite></testsuites>"
    )


def stub(body: str | None, *, exit_code: int = 0) -> str:
    """A ``test`` command template writing ``body`` to ``{report}``.

    ``body=None`` writes no report at all, standing in for a runner that
    matched nothing and produced nothing.
    """
    write = f"pathlib.Path(sys.argv[1]).write_text({body!r}); " if body is not None else ""
    src = f"import sys, pathlib; {write}sys.exit({exit_code})"
    return f"{PY} -c {shlex.quote(src)} {{report}} {{target}}"


def config(*, test: str, extra: str = "") -> str:
    """A ``.onigiri.toml`` body wrapping ``test`` in a TOML basic string.

    A stub template carries both quote characters, so it has to be escaped
    rather than pasted between quotes. json.dumps produces exactly the escapes a
    TOML basic string accepts.
    """
    return f"[commands]\ntest = {json.dumps(test)}\n{extra}"
