"""HTML page routes. Tasks 4-8 fill this out one view at a time.

Task 4 adds the table view: the primary surface, a filterable grid over any
item selection.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from onigiri import brief, config, docs, events, links as links_mod
from onigiri import items as items_mod
from onigiri import labels, query, search
from onigiri.models import Goal, Item, Label
from onigiri.web import charts
from onigiri.web.app import get_conn, templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def index(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    """The summary page: executive view with projects, red items, due items, and unfiled.

    Shows every project with rollup counts by status, what is red, what is due,
    and what is unfiled across items, notes, and goals.
    """
    # Gather all projects with their item counts
    projects = query.list_items(conn, kind="project")

    # For each status, build a rollup count per project
    project_counts: dict[str, dict[str, int]] = {p.key: {} for p in projects}
    for status in query.STATUSES:
        items_by_status = query.list_items(conn, status=status)
        for item in items_by_status:
            # Extract the project key from the item path (first segment)
            if "/" in item.path:
                project_key = item.path.split("/")[0]
                if project_key in project_counts:
                    project_counts[project_key][status] = (
                        project_counts[project_key].get(status, 0) + 1
                    )

    # Get the brief: due, red, working, and unfiled counts
    brief_data = brief.build_brief(conn)

    # Get unfiled items, notes, goals
    unfiled_data = query.unfiled(conn)

    # Get goals with their advancing epics (both triaged and unfiled)
    # ponytail: one query per goal to find advancing epics. At typical goal counts
    # this is not an N+1 (usually < 10 goals); if a vault grows to 100+ goals,
    # batch this into a single query that joins link → epic.
    goals: list[tuple[Goal, list[Item]]] = []
    all_goals = [
        Goal.from_row(r)
        for r in conn.execute("SELECT * FROM goal ORDER BY created_at")
    ]
    # Only show goals that either have advancing epics or are triaged
    for goal in all_goals:
        goal_links = links_mod.links_for(conn, goal.slug, predicate="advances")
        advancing_epics: list[Item] = []
        for link in goal_links:
            # The link points from epic to goal, so src is the epic
            if link.src_type == "item":
                epic_row = conn.execute(
                    "SELECT * FROM item WHERE id = ?", (link.src_id,)
                ).fetchone()
                if epic_row is not None:
                    advancing_epics.append(Item.from_row(epic_row))
        # Only include goals that have advancing epics (goals with links section)
        if advancing_epics:
            goals.append((goal, advancing_epics))

    # Collect goal slugs that have advancing epics (to avoid showing them twice)
    goal_slugs_with_links = {goal.slug for goal, _ in goals}

    return templates.TemplateResponse(
        request, "summary.html",
        {
            "projects": projects,
            "project_counts": project_counts,
            "red_items": brief_data.red,
            "due_items": brief_data.due,
            "working_items": brief_data.working,
            "unfiled_items": unfiled_data["items"],
            "unfiled_notes": unfiled_data["notes"],
            "unfiled_goals": unfiled_data["goals"],
            "goal_slugs_with_links": goal_slugs_with_links,
            "goals": goals,
            "statuses": query.STATUSES,
        },
    )


#: Column order for the table header, left to right, with display text.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("key", "Key"),
    ("kind", "Kind"),
    ("status", "Status"),
    ("test", "Test"),
    ("labels", "Labels"),
    ("due", "Due"),
    ("title", "Title"),
)

#: One row is (item, its labels). A sort key reads both — labels needs the
#: side list, everything else reads the item.
_Row = tuple[Item, list[Label]]

#: A `sort` value the caller does not recognise falls back to the default
#: order (priority desc, key) rather than 500ing — an old bookmark or a typed
#: URL should degrade, not break.
_SORT_KEYS: dict[str, Callable[[_Row], Any]] = {
    "key": lambda row: row[0].key,
    "kind": lambda row: row[0].kind,
    "status": lambda row: row[0].status,
    "test": lambda row: row[0].test_status,
    "due": lambda row: (row[0].due is None, row[0].due or ""),
    "title": lambda row: row[0].title.lower(),
    "labels": lambda row: ",".join(label.name for label in row[1]),
}


def _narrow(
    conn: sqlite3.Connection,
    candidates: Iterable[Item],
    *,
    status: str | None,
    kind: str | None,
    test_status: str | None,
    label: str | None,
    under: str | None,
) -> list[Item]:
    """Apply the same filters :func:`query.list_items` would, in Python.

    Used only on search results — ``search.search`` has no WHERE clauses of
    its own, so once it hands back item hits the other query params narrow
    that list exactly as they would have narrowed a ``list_items`` call.
    """
    under_path = items_mod.require_item(conn, under).path if under else None
    # Same normalisation query.list_items applies before comparing labels.
    label_clean = " ".join(label.split()).lower() if label else None

    out = []
    for it in candidates:
        if status and it.status != status:
            continue
        if kind and it.kind != kind:
            continue
        if test_status and it.test_status != test_status:
            continue
        if under_path and not it.path.startswith(under_path + "/"):
            continue
        if label_clean:
            names = {lbl.name for lbl in labels.for_ident(conn, it.key)}
            if label_clean not in names:
                continue
        out.append(it)
    return out


@router.get("/table", response_class=HTMLResponse)
def table(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    status: str | None = None,
    kind: str | None = None,
    label: str | None = None,
    test: str | None = None,
    under: str | None = None,
    q: str | None = None,
    sort: str | None = None,
) -> HTMLResponse:
    """The filterable grid over any item selection — the primary surface.

    With no ``q`` this is one ``query.list_items`` call — it already does all
    the filtering, so the route does none of its own. With ``q``, results
    come from ``search.search`` (item hits only; notes are Task 7's view) and
    the other filters narrow that list in :func:`_narrow`.

    If an unknown item key is passed in the ``under`` filter, render the table
    empty with a message naming the unknown key.
    """
    unknown_under_key: str | None = None
    results_capped: bool = False
    search_limit: int = 20
    try:
        if q:
            hits = search.search(conn, q, want_notes=False, limit=search_limit)
            found = (items_mod.get_item(conn, hit.ident) for hit in hits)
            candidates = [it for it in found if it is not None]
            matched = _narrow(
                conn, candidates, status=status, kind=kind, test_status=test,
                label=label, under=under,
            )
            # ponytail: results_capped tells the template to show a limit message.
            # If we got exactly search_limit items, there might be more results.
            results_capped = len(hits) == search_limit
        else:
            matched = query.list_items(
                conn, status=status, kind=kind, test_status=test, under=under, label=label,
            )
    except KeyError as e:
        # If under= references a non-existent item, show empty results.
        if "no item with key" in str(e):
            unknown_under_key = under
            matched = []
        else:
            raise

    # ponytail: one labels query per row. Fine at the 200-row ceiling
    # list_items already caps at — each is a sub-millisecond indexed lookup
    # against a local SQLite file. If this view ever lists thousands of rows,
    # add a batched labels.for_idents(conn, idents) -> dict[str, list[Label]]
    # instead of looping here.
    rows: list[_Row] = [(it, labels.for_ident(conn, it.key)) for it in matched]

    key_fn = _SORT_KEYS.get(sort or "")
    if key_fn is not None:
        rows = sorted(rows, key=key_fn)

    base_params = {
        k: v for k, v in {
            "status": status, "kind": kind, "label": label, "test": test,
            "under": under, "q": q,
        }.items() if v
    }
    sort_links = {
        column_id: "/table?" + urlencode({**base_params, "sort": column_id})
        for column_id, _ in COLUMNS
    }

    return templates.TemplateResponse(
        request, "table.html",
        {
            "rows": rows,
            "columns": COLUMNS,
            "sort_links": sort_links,
            "q": q,
            "status": status,
            "kind": kind,
            "label": label,
            "test": test,
            "under": under,
            "unknown_under_key": unknown_under_key,
            "results_capped": results_capped,
            "search_limit": search_limit,
        },
    )


@router.get("/board", response_class=HTMLResponse)
def board(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    under: str | None = None,
) -> HTMLResponse:
    """The kanban board: one column per status, optionally scoped to a subtree.

    Each column is `query.list_items` filtered by that status (and `under`,
    when given), sorted by position — the drag order — with key as the
    tiebreak for items that share a position (new items all default to 0).

    An unknown `under` key renders the board with every column empty and a
    message, matching /table's degrade-don't-500 behaviour for the same case.
    """
    unknown_under_key: str | None = None
    columns: dict[str, list[tuple[Item, list[Label]]]] = {status: [] for status in query.STATUSES}
    try:
        for status in query.STATUSES:
            matched = sorted(
                query.list_items(conn, status=status, under=under),
                key=lambda it: (it.position, it.key),
            )
            columns[status] = [(it, labels.for_ident(conn, it.key)) for it in matched]
    except KeyError as e:
        if "no item with key" in str(e):
            unknown_under_key = under
        else:
            raise

    return templates.TemplateResponse(
        request, "board.html",
        {
            "statuses": query.STATUSES,
            "columns": columns,
            "under": under,
            "unknown_under_key": unknown_under_key,
        },
    )


@router.get("/item/{key}", response_class=HTMLResponse)
def item_view(
    request: Request, key: str, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    """One item in full: its ancestry, children, labels, and event history.

    The event history is the point of this view — it is what makes
    human-versus-agent attribution visible.

    An unknown key renders the 404 page rather than raising — a stale
    bookmark or a mistyped key in the address bar should degrade, not 500.
    """
    item = items_mod.get_item(conn, key)
    if item is None:
        return templates.TemplateResponse(
            request, "404.html", {"key": key}, status_code=404
        )

    # `path` is the `/`-joined key chain from root to self, so the ancestor
    # keys are everything but the last segment — no recursive parent walk.
    ancestor_keys = item.path.split("/")[:-1]
    ancestors = [items_mod.require_item(conn, k) for k in ancestor_keys]

    return templates.TemplateResponse(
        request, "item.html",
        {
            "item": item,
            "ancestors": ancestors,
            "children": items_mod.children(conn, key),
            "item_labels": labels.for_ident(conn, key),
            "history": events.for_item(conn, key),
        },
    )


@router.get("/notes", response_class=HTMLResponse)
def notes_list(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    kind: str | None = None,
    label: str | None = None,
) -> HTMLResponse:
    """Every note, filterable by kind and label — the entry point to the editor."""
    notes = query.list_notes(conn, kind=kind, label=label)
    # ponytail: one labels query per row, same tradeoff /table already makes
    # at the 200-row ceiling list_notes shares with list_items.
    rows = [(note, labels.for_ident(conn, note.slug)) for note in notes]
    return templates.TemplateResponse(
        request, "notes.html", {"rows": rows, "kind": kind, "label": label},
    )


@router.get("/notes/{slug}", response_class=HTMLResponse)
def note_view(
    request: Request, slug: str, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    """One note: a textarea holding its body, and a live preview beside it.

    An unknown slug renders the 404 page rather than raising, matching
    ``item_view``'s degrade-don't-500 behaviour for a stale link.
    """
    note = docs.get_note(conn, slug)
    if note is None:
        return templates.TemplateResponse(
            request, "404.html", {"key": slug}, status_code=404
        )
    return templates.TemplateResponse(
        request, "note.html",
        {"note": note, "note_labels": labels.for_ident(conn, slug)},
    )


@router.get("/charts", response_class=HTMLResponse)
def charts_view(request: Request) -> HTMLResponse:
    """Every configured chart: the shipped examples, plus anything under
    ``~/.config/onigiri/charts/``.

    No `Depends(get_conn)` here — `charts.render` opens (and closes) its own
    read-only connection per chart, because each one needs its own SQLite
    authorizer for the life of exactly one query.

    Each chart is rendered independently: a config that fails to parse, or
    whose query fails, or whose mark or fields are wrong, shows its error
    beside the charts that loaded fine rather than taking the whole page
    down.
    """
    db_path = config.db_path()
    results: list[tuple[charts.ChartConfig, dict[str, object] | None, str | None]] = []
    for cfg in charts.load_all():
        if cfg.error is not None:
            results.append((cfg, None, cfg.error))
            continue
        try:
            spec = charts.render(db_path, cfg)
        except charts.ChartError as exc:
            results.append((cfg, None, str(exc)))
        else:
            results.append((cfg, spec, None))

    return templates.TemplateResponse(request, "charts.html", {"charts": results})
