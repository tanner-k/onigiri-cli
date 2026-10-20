"""HTML page routes: summary, table, board, item, notes, and charts.

Every route reads through :mod:`onigiri.query` (or another service module) —
no raw SQL here — and renders a Jinja2 template from ``web/templates/``. An
unknown key or slug degrades to a 200 with an empty/404 state rather than a
500, so a stale bookmark or a mistyped URL never crashes the page.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BeforeValidator

from onigiri import brief, config, docs, events, links as links_mod
from onigiri import items as items_mod
from onigiri import labels, query, search
from onigiri.models import Item, Label
from onigiri.web import charts
from onigiri.web.app import get_conn, templates


class UnknownProject(Exception):
    """``?project=`` names no project; rendered as an HTML 404 by the app."""

    def __init__(self, key: str) -> None:
        super().__init__(f"Unknown project: {key}")
        self.key = key


def project_context(request: Request, conn: sqlite3.Connection, key: str | None) -> dict:
    """Template context for the project selector and scoped links.

    Raises:
        UnknownProject: ``key`` is not a project.
    """
    selected = items_mod.get_item(conn, key) if key else None
    if key and (selected is None or selected.kind != "project"):
        raise UnknownProject(key)

    def project_url(url: str) -> str:
        if not key:
            return url
        parts = urlsplit(url)
        params = dict(parse_qsl(parts.query))
        params["project"] = key
        return urlunsplit(parts._replace(query=urlencode(params)))

    def blocker_url(item_key: str) -> str:
        url = f"/item/{item_key}"
        if key:
            # An explicitly linked blocker may belong to another project.
            item = items_mod.require_item(conn, item_key)
            url += "?" + urlencode({"project": item.path.split("/")[0]})
        return url + "#context"

    path = request.url.path
    if path.startswith("/item/"):
        path = "/"
    elif path.startswith("/notes/"):
        path = "/notes"
    elif path.startswith("/goals/"):
        path = "/goals"
    return {
        "all_projects": sorted(query.list_items(conn, kind="project", limit=-1),
                               key=lambda item: (item.title.lower(), item.key)),
        "selected_project": selected,
        "project_key": key,
        "project_url": project_url,
        "blocker_url": blocker_url,
        "project_action": path,
        # A subtree from the previous project must not hide the new selection.
        "project_filters": [(name, value) for name, value in request.query_params.multi_items()
                            if name not in {"project", "under"}],
    }


def _project_context(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> None:
    key = request.query_params.get("project") or None
    request.state.project = key
    request.state.project_context = project_context(request, conn, key)


def _page(request: Request, name: str, context: dict, **kwargs) -> HTMLResponse:
    return templates.TemplateResponse(
        request, name, {**request.state.project_context, **context}, **kwargs
    )


def _in_project(item: Item, project: str | None) -> bool:
    return not project or item.path == project or item.path.startswith(project + "/")


router = APIRouter(dependencies=[Depends(_project_context)])

DASHBOARD_LABELS = {
    "total": "tasks",
    "not_applicable": "Not applicable",
    "completion_evidence": "Completion evidence needs review",
}


def _age(updated_at: str) -> str:
    """A compact age from Onigiri's ISO timestamps for dashboard context."""
    then = datetime.fromisoformat(updated_at)
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    now = datetime.now(UTC)
    seconds = max(0, int((now - then).total_seconds()))
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def _dashboard_meta(conn: sqlite3.Connection, item: Item) -> dict[str, str | None]:
    """The claim, age, and current evidence state displayed beside an item."""
    evidence = items_mod.assess_completion_evidence(conn, item) if item.kind == "task" else None
    return {
        "owner": item.claim_owner,
        "session": item.claim_session,
        "age": _age(item.updated_at),
        "updated_at": item.updated_at,
        "evidence": evidence.state if evidence else None,
        "evidence_reason": evidence.reason if evidence else None,
    }


def _scope_overview(conn: sqlite3.Connection, key: str) -> dict[str, object]:
    """Shared read-only rollup and exception overview for one dashboard scope."""
    exceptions = query.scoped_exceptions(conn, key)
    return {
        "rollup": query.progress_rollup(conn, key),
        "exceptions": exceptions,
        "has_exceptions": any(page["items"] for page in exceptions.values()),
    }


@router.get("/", response_class=HTMLResponse)
def index(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    """The summary page: executive view with projects, red items, and due items.

    Shows every project with rollup counts by status, what is red, and what is due.
    """
    # Gather all projects with their item counts. status_counts is not capped
    # at list_items' 200-row limit — a rollup has to answer the real total.
    project = request.state.project
    projects = query.list_items(conn, kind="project", project=project, limit=-1)
    project_counts: dict[str, dict[str, int]] = {
        p.key: query.status_counts(conn, under=p.key) for p in projects
    }
    project_overviews = {p.key: _scope_overview(conn, p.key) for p in projects}

    # Get the brief: due, red, and working items.
    brief_data = brief.build_brief(conn, project=project)

    return _page(
        request, "summary.html",
        {
            "projects": projects,
            "project_counts": project_counts,
            "project_overviews": project_overviews,
            "dashboard_labels": DASHBOARD_LABELS,
            "red_items": brief_data.red,
            "due_items": brief_data.due,
            "working_items": brief_data.working,
            "active_goals": query.list_goals(conn, status="active", limit=5, project=project),
            "active_goal_count": query.goal_count(conn, status="active", project=project),
            "statuses": query.STATUSES,
        },
    )


@router.get("/goals", response_class=HTMLResponse)
def goals_list(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    status: Annotated[
        Literal[docs.GOAL_STATUSES] | None,
        BeforeValidator(lambda value: None if value == "" else value),
    ] = None,
) -> HTMLResponse:
    """Every goal, optionally narrowed to one outcome status."""
    return _page(
        request,
        "goals.html",
        {
            "goals": query.list_goals(conn, status=status, project=request.state.project),
            "goal_statuses": docs.GOAL_STATUSES,
            "status": status,
        },
    )


@router.get("/goals/{slug}", response_class=HTMLResponse)
def goal_view(
    request: Request, slug: str, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    """One goal, the work advancing it, and its isolated event history."""
    goal = docs.get_goal(conn, slug)
    if goal is None or (request.state.project and not query.related_to_project(
        conn, "goal", goal.id, request.state.project
    )):
        return _page(
            request, "404.html", {"key": slug}, status_code=404
        )

    advancing: list[Item] = []
    seen_ids: set[int] = set()
    for link in links_mod.links_for(
        conn, slug, type_="goal", predicate="advances"
    ):
        for type_, item_id in ((link.src_type, link.src_id), (link.dst_type, link.dst_id)):
            if type_ == "item" and item_id not in seen_ids:
                item = query.item_by_id(conn, item_id)
                if item is not None and _in_project(item, request.state.project):
                    advancing.append(item)
                    seen_ids.add(item.id)

    return _page(
        request,
        "goal.html",
        {
            "goal": goal,
            "goal_statuses": docs.GOAL_STATUSES,
            "advancing": advancing,
            "history": events.for_goal(conn, slug),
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
            names = {lbl.name for lbl in labels.for_ident(conn, it.key, type_="item")}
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
    come from ``search.search_text`` (item hits only; notes are Task 7's view) and
    the other filters narrow that list in :func:`_narrow`.

    If an unknown item key is passed in the ``under`` filter, render the table
    empty with a message naming the unknown key.
    """
    unknown_under_key: str | None = None
    results_capped: bool = False
    search_limit: int = 20
    try:
        if q:
            hits = search.search_text(conn, q, want_notes=False, limit=search_limit,
                                      project=request.state.project)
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
                project=request.state.project,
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
    rows: list[_Row] = [(it, labels.for_ident(conn, it.key, type_="item")) for it in matched]

    key_fn = _SORT_KEYS.get(sort or "")
    if key_fn is not None:
        rows = sorted(rows, key=key_fn)

    base_params = {
        k: v for k, v in {
            "status": status, "kind": kind, "label": label, "test": test,
            "under": under, "q": q, "project": request.state.project,
        }.items() if v
    }
    sort_links = {
        column_id: "/table?" + urlencode({**base_params, "sort": column_id})
        for column_id, _ in COLUMNS
    }

    return _page(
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
    columns: dict[str, list[tuple[Item, list[Label], dict[str, str | None]]]] = {
        status: [] for status in query.STATUSES
    }
    scope_overview: dict[str, object] | None = None
    try:
        for status in query.STATUSES:
            matched = sorted(
                query.list_items(conn, status=status, under=under, project=request.state.project),
                key=lambda it: (it.position, it.key),
            )
            columns[status] = [
                (it, labels.for_ident(conn, it.key, type_="item"), _dashboard_meta(conn, it))
                for it in matched
            ]
        scope = under or request.state.project
        if scope and _in_project(items_mod.require_item(conn, scope), request.state.project):
            scope_overview = _scope_overview(conn, scope)
    except KeyError as e:
        if "no item with key" in str(e):
            unknown_under_key = under
        else:
            raise

    return _page(
        request, "board.html",
        {
            "statuses": query.STATUSES,
            "columns": columns,
            "under": under,
            "unknown_under_key": unknown_under_key,
            "scope_overview": scope_overview,
            "scope_key": under or request.state.project,
            "dashboard_labels": DASHBOARD_LABELS,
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
    if item is None or not _in_project(item, request.state.project):
        return _page(
            request, "404.html", {"key": key}, status_code=404
        )

    # `path` is the `/`-joined key chain from root to self, so the ancestor
    # keys are everything but the last segment — no recursive parent walk.
    ancestor_keys = item.path.split("/")[:-1]
    ancestors = [items_mod.require_item(conn, k) for k in ancestor_keys]

    return _page(
        request, "item.html",
        {
            "item": item,
            "ancestors": ancestors,
            "children": items_mod.children(conn, key),
            "item_labels": labels.for_ident(conn, key, type_="item"),
            "history": events.for_item(conn, key),
            "item_meta": _dashboard_meta(conn, item),
            "scope_overview": _scope_overview(conn, key),
            "dashboard_labels": DASHBOARD_LABELS,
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
    notes = query.list_notes(conn, kind=kind, label=label, project=request.state.project)
    # ponytail: one labels query per row, same tradeoff /table already makes
    # at the 200-row ceiling list_notes shares with list_items.
    rows = [(note, labels.for_ident(conn, note.slug, type_="note")) for note in notes]
    return _page(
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
    if note is None or (request.state.project and not query.related_to_project(
        conn, "note", note.id, request.state.project
    )):
        return _page(
            request, "404.html", {"key": slug}, status_code=404
        )
    return _page(
        request, "note.html",
        {"note": note, "note_labels": labels.for_ident(conn, slug, type_="note")},
    )


@router.get("/charts", response_class=HTMLResponse)
def charts_view(request: Request) -> HTMLResponse:
    """Every configured chart: the shipped examples, plus anything under
    ``~/.config/onigiri/charts/``.

    `charts.render` opens its own read-only connection per chart for the
    SQLite authorizer. The shared project selector uses the request connection.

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
            if request.state.project and cfg.source.parent != charts.EXAMPLES_DIR:
                results.append((cfg, None, "Select All projects to view this chart."))
                continue
            spec = charts.render(db_path, cfg, {"project": request.state.project})
        except charts.ChartError as exc:
            results.append((cfg, None, str(exc)))
        else:
            results.append((cfg, spec, None))

    return _page(request, "charts.html", {"charts": results})
