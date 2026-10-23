"""The Markdown report for an evaluation run: a summary, every question, every miss.

``evaluation`` re-exports :func:`render_report` and :func:`write_report`; import
them from there. This module imports ``evaluation`` only inside functions, since
``evaluation`` imports this one.
"""

from __future__ import annotations

import statistics
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from onigiri.evaluation import Question, Run, Score

#: Where ``oni eval run`` writes its report by default, relative to the working directory.
REPORT_DIR = Path("docs/reports")
#: What the header says each method does, so a reader knows what its columns mean.
METHOD_LEGEND = (
    "A = unscoped search, then next, then context (rows in that order).",
    "D = full tree in tree order, then every project note, so its hit@5 reflects tree order"
    " and Found is the meaningful D column.",
    "recall = scoped recall, plus live memories when it reports any, plus up to 5 --expand"
    " calls; expansions counted until an expected record appears. Its hit@5 and rank look"
    " only at the rows before the first --expand; Found counts every row.",
)


def _percent(values: list[float]) -> str:
    """The mean of ``values`` as a whole percent; ``–`` when there are none."""
    return f"{int(100 * sum(values) / len(values) + 0.5)}%" if values else "–"


def _idents(idents: tuple[str, ...]) -> str:
    """Idents as code spans separated by commas; ``–`` when there are none."""
    return ", ".join(f"`{ident}`" for ident in idents) or "–"


def _cell(text: str) -> str:
    """``text`` made safe inside a table cell, where a bare ``|`` would end the cell."""
    return text.replace("|", "\\|")


def _summary_row(method: str, scores: list[Score]) -> str:
    from onigiri.evaluation import EXPAND_LIMIT

    chars = [s.chars for s in scores]
    cells = [
        method,
        _percent([float(s.hit_at_5) for s in scores]),
        _percent([float(s.found) for s in scores]),
        _percent([float(s.latest) for s in scores if s.latest is not None]),
        _percent([float(s.decision_current) for s in scores if s.decision_current is not None]),
        _percent([s.unrelated_rate for s in scores]),
        str(int(statistics.median(chars) + 0.5)),
        str(max(chars)),
    ]
    if method == "recall":
        spent = Counter(s.expansions for s in scores)
        cells.append(" · ".join(
            [*(f"{n}: {spent[n]}" for n in range(EXPAND_LIMIT + 1)), f"miss: {spent[None]}"]
        ))
    else:
        cells.append("–")
    return "| " + " | ".join(cells) + " |"


def _summary(result: Run) -> list[str]:
    from onigiri.evaluation import METHODS

    rows = [
        _summary_row(method, [s for s in result.scores if s.method == method])
        for method in METHODS
        if any(s.method == method for s in result.scores)
    ]
    return [
        "## Summary",
        "",
        "| Method | hit@5 | Found | Latest | Decision current | Unrelated (mean) "
        "| Chars (median) | Chars (max) | Expansions |",
        "|---|---|---|---|---|---|---|---|---|",
        *rows,
    ]


def _per_question(result: Run) -> list[str]:
    mark = {True: "✓", False: "✗"}
    rows = [
        f"| {_cell(s.question)} | {s.method} | {mark[s.hit_at_5]} | {mark[s.found]} | {s.chars} "
        f"| {_cell(_idents(s.top))} |"
        for s in result.scores
    ]
    return ["## Questions", "", "| Question | Method | hit@5 | Found | Chars | Top 5 |",
            "|---|---|---|---|---|---|", *rows]


def _causes(s: Score, q: Question) -> list[str]:
    """Why each failed metric failed, in the order hit@5, latest, decision."""
    causes: list[str] = []
    if not s.hit_at_5:
        if s.rank is not None:
            causes.append(f"hit@5 found at rank {s.rank}")
        elif s.found:
            causes.append("hit@5 found only by --expand")
        else:
            causes.append("hit@5 never returned")
    if s.latest is False:
        causes.append(f"latest {q.latest} not returned")
    if s.decision_current is False:
        parts = [] if s.decision_returned else [f"decision {q.decision} not returned"]
        if s.withdrawn:
            parts.append(f"withdrawn decision returned: {', '.join(s.withdrawn)}")
        causes.append("; ".join(parts))
    return causes


def _misses(result: Run) -> list[str]:
    asked = {q.id: q for q in result.labels}
    entries: list[str] = []
    for s in result.scores:
        failed = [
            name
            for name, ok in (("hit@5", s.hit_at_5), ("latest", s.latest),
                             ("decision", s.decision_current))
            if ok is False
        ]
        if not failed:
            continue
        q = asked[s.question]
        wanted = [f"any of {_idents(q.expect)}"]
        if q.latest is not None:
            wanted.append(f"latest `{q.latest}`")
        if q.decision is not None:
            wanted.append(f"decision `{q.decision}`")
        entries += [
            f"- **{s.question}** ({s.method}): {' '.join(q.text.split())}",
            f"  - missed: {', '.join(failed)}",
            f"  - cause: {'; '.join(_causes(s, q))}",
            f"  - expected: {'; '.join(wanted)}",
            f"  - top 5: {_idents(s.top)}",
            *([f"  - source: {q.source}"] if q.source else []),
        ]
    return ["## Misses", "", *(entries or ["No misses."])]


def render_report(result: Run) -> str:
    """The Markdown report: header, summary, every question, and every miss.

    A pure function of ``result``. It never grades a method; the pass bar is the
    developer's (ONI-54).
    """
    asked_from = f"`{result.questions_file}`" if result.questions_file else "(not given)"
    header = [
        "# Recall evaluation",
        "",
        f"- Questions file: {asked_from}",
        f"- Snapshot: `{result.snapshot}`",
        f"- Snapshot sha256: `{result.snapshot_sha256}`",
        f"- Run at: {result.at}",
        f"- Questions: {result.questions}",
        "",
        "Pass bar: not set (ONI-54).",
        "",
        "Methods:",
        "",
        *(f"- {line}" for line in METHOD_LEGEND),
    ]
    sections = [header, _summary(result), _per_question(result), _misses(result)]
    return "\n\n".join("\n".join(section) for section in sections) + "\n"


def report_path(at: str, path: Path | None = None) -> Path:
    """Where the report goes: ``path``, or ``docs/reports/<run date>-recall-eval.md``.

    Args:
        at: The run time, ``YYYY-MM-DDTHH:MM:SS``; its date names the default file.
        path: The path the caller chose.

    Raises:
        ValueError: the file already exists.
    """
    path = path or REPORT_DIR / f"{at[:10]}-recall-eval.md"
    if path.exists():
        raise ValueError(_exists(path))
    return path


def _exists(path: Path) -> str:
    return f"report already exists: {path}; pass --report to choose another path"


def write_report(result: Run, path: Path | None = None) -> Path:
    """Write the report to ``path``, or ``docs/reports/<run date>-recall-eval.md``.

    Args:
        result: The run to report.
        path: Where to write it; missing parent directories are created.

    Returns:
        The path written.

    Raises:
        ValueError: the file already exists or cannot be written.
    """
    path = report_path(result.at, path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as handle:  # never replaces a file
            handle.write(render_report(result))
    except OSError as exc:
        if isinstance(exc, FileExistsError) and path.exists():  # lost a race to another writer
            raise ValueError(_exists(path)) from exc
        raise ValueError(f"{path}: {exc.strerror or exc}") from exc
    return path
