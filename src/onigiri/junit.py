"""Reading a per-test verdict out of a JUnit XML report.

Two callers need this, on opposite sides of the process boundary:
:mod:`onigiri.ci` parses a report downloaded from GitHub Actions, and
:mod:`onigiri.runner` parses one the local `test` command just wrote. Both ask
the same question — *did this exact test execute, and did it pass* — so they
ask it in one place.

The hard part is that a node id and a JUnit testcase are the same test spelled
two different ways. pytest's ``tests/test_auth.py::test_login`` is emitted as
``classname="tests.test_auth" name="test_login"``; the ``path::name`` form the
database stores never appears verbatim. :func:`normalize` collapses both
spellings onto one comparison form so :func:`lookup` can match them.

Stdlib only, and it imports nothing from Onigiri, so both callers can depend on
it without an import cycle.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from pathlib import Path

# Suffixes stripped from the file segment so `tests/test_auth.py` and the
# dotted module `tests.test_auth` compare equal. An explicit list, not a
# "drop anything after the last dot" rule: `tests.api` is a package segment,
# and eating it would merge two unrelated modules into one key.
SOURCE_SUFFIXES: tuple[str, ...] = (
    ".py", ".pyi",
    ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".rs", ".go", ".java", ".rb", ".kt",
)


class JUnitError(Exception):
    """A JUnit XML report is missing, malformed, or otherwise unusable."""


def normalize(node_id: str) -> str:
    """Canonical comparison form for a test node id.

    Everything before the **last** ``::`` is a location — a file, optionally
    followed by a class — and becomes one dotted prefix with any source-file
    extension removed. Everything after it is the test name and is left
    completely alone, so a parametrize id like ``test_x[case-1]`` survives with
    its brackets intact.

    ``tests/test_auth.py::TestSession::test_expiry`` and the JUnit pair
    ``classname="tests.test_auth.TestSession" name="test_expiry"`` both become
    ``tests.test_auth.TestSession::test_expiry``.

    A bare name with no ``::`` has no location to canonicalise and is returned
    stripped. The function is idempotent: normalizing its own output is a no-op.
    """
    location, sep, name = node_id.rpartition("::")
    if not sep:
        return node_id.strip()

    head, _, rest = location.partition("::")
    head = head.replace("\\", "/").strip("/")
    for suffix in SOURCE_SUFFIXES:
        if head.endswith(suffix):
            head = head[: -len(suffix)]
            break
    parts = [head.replace("/", "."), *(p for p in rest.split("::") if p)]
    return ".".join(parts) + "::" + name


def node_ids(case: ET.Element) -> list[str]:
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

    Each testcase is filed under both its literal id forms and their normalized
    equivalents, so :func:`lookup` is two dict reads rather than a scan.

    When two testcases collapse onto the same id — an ambiguous bare name from
    two files — red wins. Fail safe.

    Raises:
        JUnitError: no files were given, or one is not valid XML.
    """
    files = list(paths)
    if not files:
        raise JUnitError("no JUnit XML files to parse")

    results: dict[str, str] = {}
    for path in files:
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            raise JUnitError(f"{path} is not valid XML: {exc}") from exc
        for case in root.iter("testcase"):
            if case.find("skipped") is not None:
                continue
            failed = case.find("failure") is not None or case.find("error") is not None
            status = "red" if failed else "green"
            for node_id in node_ids(case):
                for key in (node_id, normalize(node_id)):
                    if results.get(key) == "red":
                        continue  # red already recorded for this id; never downgrade
                    results[key] = status
    return results


def lookup(results: Mapping[str, str], target: str) -> str | None:
    """The verdict for ``target``, or None when it named no executed test.

    None is the load-bearing case: it means the report contains no evidence
    this target ran. A stale target, a typo, and a skip all land here, and all
    of them must be red — never green on an exit code that proved nothing.
    """
    found = results.get(target)
    if found is None:
        found = results.get(normalize(target))
    return found
