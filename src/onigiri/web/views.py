"""HTML page routes: summary, table, board, item, notes, and charts.

Every route reads through :mod:`onigiri.query` (or another service module) —
no raw SQL here — and renders a Jinja2 template from ``web/templates/``. An
unknown key or slug degrades to a 200 with an empty/404 state rather than a
500, so a stale bookmark or a mistyped URL never crashes the page.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BeforeValidator

from onigiri import config, docs, events, links as links_mod, memory as memory_mod
from onigiri import items as items_mod
from onigiri import keys, labels, query, search
from onigiri.models import Item, Label
from onigiri.web import charts
from onigiri.web.app import get_conn, templates


class UnknownProject(Exception):
    """``?project=`` names no project; rendered as an HTML 404 by the app."""

    def __init__(self, key: str) -> None:
        super().__init__(f"Unknown project: {key}")
        self.key = key


def project_color(key: str) -> int:
    """Stable project accent; keep the browser's code-point sum in sync."""
    return sum(map(ord, key)) % 8


def project_context(request: Request, conn: sqlite3.Connection, project: query.ProjectScope) -> dict:
    """Visible project toggles, the history window, and bookmarkable links."""
    selected_keys = list(dict.fromkeys([project] if isinstance(project, str) else project or []))
    for key in selected_keys:
        selected = items_mod.get_item(conn, key)
        if selected is None or selected.kind != "project":
            raise UnknownProject(key)
    show_closed = request.query_params.get("show_closed") == "1"
    scope_fields = [("project", key) for key in selected_keys]
    if show_closed:
        scope_fields.append(("show_closed", "1"))

    def project_url(url: str) -> str:
        parts = urlsplit(url)
        params = [(name, value) for name, value in parse_qsl(parts.query, keep_blank_values=True)
                  if name not in {"project", "show_closed"}]
        return urlunsplit(parts._replace(query=urlencode(params + scope_fields)))

    def item_url(item_key: str) -> str:
        """The item's page, switching to its project when the selection excludes it."""
        url = f"/item/{item_key}"
        item = items_mod.require_item(conn, item_key)
        if selected_keys and not _in_project(item, selected_keys):
            params = [("project", item.path.split("/")[0])]
            if show_closed:
                params.append(("show_closed", "1"))
            return url + "?" + urlencode(params)
        return project_url(url)

    def blocker_url(item_key: str) -> str:
        return item_url(item_key) + "#context"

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
        "project_keys": selected_keys,
        "project_color": project_color,
        "show_closed": show_closed,
        "scope_fields": scope_fields,
        "project_url": project_url,
        "item_url": item_url,
        "blocker_url": blocker_url,
        "project_action": path,
        # Changing projects leaves any previous subtree behind.
        "project_filters": [(name, value) for name, value in request.query_params.multi_items()
                            if name not in {"project", "under", "scope"}],
        "history_filters": [(name, value) for name, value in request.query_params.multi_items()
                            if name != "show_closed"],
    }


def _project_context(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> None:
    # Pane inspection has its own item scope, even if the center URL is stale.
    project = [] if request.url.path.startswith("/workspace/items/") else list(
        dict.fromkeys(key for key in request.query_params.getlist("project") if key)
    )
    request.state.project = project
    request.state.closed_before = (
        None if request.query_params.get("show_closed") == "1" else
        (datetime.fromisoformat(keys.now()) - timedelta(days=7)).isoformat()
    )
    request.state.project_context = project_context(request, conn, project)


def _page(request: Request, name: str, context: dict, **kwargs) -> HTMLResponse:
    return templates.TemplateResponse(
        request, name, {**request.state.project_context, **context}, **kwargs
    )


def _in_project(item: Item, project: query.ProjectScope) -> bool:
    selected = [project] if isinstance(project, str) else project or []
    return not selected or any(item.path == key or item.path.startswith(key + "/") for key in selected)


router = APIRouter(dependencies=[Depends(_project_context)])


@router.get("/sessions", response_class=HTMLResponse)
def sessions_page(request: Request, scope: str | None = None,
                  conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    """Launch at any hierarchy level and return to the desktop's saved sessions."""
    from onigiri.web.session_api import session_options

    if request.app.state.agent_sessions is None:
        raise HTTPException(404, "Agent terminals are available in the desktop app")
    if scope:
        item = items_mod.get_item(conn, scope)
        if item is None or not _in_project(item, request.state.project):
            return _page(request, "404.html", {"key": scope}, status_code=404)
    return _page(request, "sessions.html", {
        "session_items": session_options(conn, project=request.state.project),
        "initial_scope": scope or "",
    })

DASHBOARD_LABELS = {
    "total": "tasks",
    "not_applicable": "Not applicable",
    "completion_evidence": "Completion evidence needs review",
    "pending_memories": "Pending decisions",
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


def _scope_overview(conn: sqlite3.Connection, key: str, closed_before: str | None = None) -> dict[str, object]:
    """Shared read-only rollup and exception overview for one dashboard scope."""
    exceptions = query.scoped_exceptions(conn, key, closed_before=closed_before)
    return {
        "rollup": query.progress_rollup(conn, key, closed_before=closed_before),
        "exceptions": exceptions,
        "has_exceptions": any(page["items"] for page in exceptions.values()),
    }


def _today_context(visible: list[Item], overviews: dict, dependency_rows: list[dict]) -> dict:
    """Readable priorities from existing work and exception data; never mutate it."""
    by_path = {item.path: item for item in visible}
    by_key = {item.key: item for item in visible}
    dependencies: dict[str, list[dict]] = {}
    attention: dict[str, dict] = {}
    truncated = any(page["truncated"] for overview in overviews.values()
                    for name, page in overview["exceptions"].items()
                    if name not in {"unresolved_dependencies", "red_checks"})

    def add_attention(title: str, url: str, reason: str, key: str, priority: int) -> None:
        # A handoff may link to several items; show the note once. An item may
        # need attention for several reasons; keep those together in one row.
        row = attention.setdefault(url, {"title": title, "url": url, "key": key, "reasons": [], "priority": priority})
        row["priority"] = min(row["priority"], priority)
        if reason not in row["reasons"]:
            row["reasons"].append(reason)

    reasons = {
        "review_needed_handoffs": (0, "Ready for your review"),
        "pending_memories": (1, "Decision needs review"),
        "completion_evidence": (4, "Completion evidence needs review"),
        "expired_claims": (5, "Claim expired — check who is continuing"),
        "stale_activity": (6, "No update in more than 7 days"),
    }
    for name, (priority, reason) in reasons.items():
        for overview in overviews.values():
            for row in overview["exceptions"][name]["items"]:
                note = row.get("note")
                url = f'/notes/{note["slug"]}' if note else f'/item/{row["key"]}#context'
                detail = reason
                if name == "completion_evidence":
                    detail += ": " + row["reason"]
                if name == "pending_memories" and row.get("state") == "stale":
                    detail = "Decision source changed — review again"
                add_attention(note["title"] if note else row["title"], url, detail, row["key"], priority)
    for row in dependency_rows:
        dependencies.setdefault(row["key"], []).append(row["blocker"])

    # The server is loopback-only, so its local day is the developer's day.
    today = date.today().isoformat()
    inside: dict[str, int] = {}
    continuing, waiting = [], []
    # Tasks first, then their wider outcomes. Priority stays explicit, and ties
    # use recent edits so the most recently touched work remains easy to find.
    ordered = sorted(visible, key=lambda item: item.updated_at, reverse=True)
    ordered.sort(key=lambda item: (-item.priority, {"task": 0, "story": 1, "epic": 2, "project": 3}[item.kind]))
    for item in ordered:
        if item.test_status == "red":
            add_attention(item.title, f"/item/{item.key}#context", "Check failed", item.key, 2)
        if item.status in {"done", "dropped"}:
            continue
        if item.due and item.due <= today:
            reason = ("Due today" if item.due == today else "Overdue") + " · " + item.due
            add_attention(item.title, f"/item/{item.key}#context", reason, item.key, 3)
        parts = item.path.split("/")
        ancestors = [by_path["/".join(parts[:n])] for n in range(1, len(parts))
                     if "/".join(parts[:n]) in by_path]
        blockers = {blocker["key"]: blocker for ancestor in [*ancestors, item]
                    for blocker in dependencies.get(ancestor.key, [])}
        waiting_parents = [ancestor for ancestor in ancestors if ancestor.status == "waiting"]
        for parent in waiting_parents:
            inside[parent.key] = inside.get(parent.key, 0) + 1
        row = {
            "item": item,
            "context": " · ".join(ancestor.title for ancestor in ancestors if ancestor.kind in {"project", "story"}),
            "age": _age(item.updated_at), "blockers": list(blockers.values()),
            "waiting_parents": waiting_parents,
        }
        # Untouched backlog behind a waiting parent is counted on that parent's
        # row instead of listed, so real blockers stay visible.
        if item.status == "waiting" or (item.status == "working" and (blockers or waiting_parents)):
            waiting.append(row)
        elif item.status == "working":
            continuing.append(row)
    waiting = [{**row, "inside": inside.get(row["item"].key, 0)} for row in waiting]
    return {"continuing": continuing, "waiting": waiting,
            "attention": sorted(attention.values(), key=lambda row: row["priority"]), "attention_truncated": truncated,
            "today_items": by_key}


@router.get("/", response_class=HTMLResponse)
def index(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    """Today: current work, review reasons, blockers, and detailed project health."""
    # Gather all projects with their item counts. status_counts is not capped
    # at list_items' 200-row limit — a rollup has to answer the real total.
    project = request.state.project
    projects = query.list_items(conn, kind="project", project=project, limit=-1)
    project_counts: dict[str, dict[str, int]] = {
        p.key: query.status_counts(conn, under=p.key, closed_before=request.state.closed_before) for p in projects
    }
    project_overviews = {p.key: _scope_overview(conn, p.key, request.state.closed_before) for p in projects}

    visible = query.list_items(conn, project=project, closed_before=request.state.closed_before, limit=-1)

    return _page(
        request, "summary.html",
        {
            "projects": projects,
            "project_counts": project_counts,
            "project_overviews": project_overviews,
            "dashboard_labels": DASHBOARD_LABELS,
            **_today_context(visible, project_overviews, query.unresolved_dependencies(
                conn, project=project, closed_before=request.state.closed_before)),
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
                if (item is not None and _in_project(item, request.state.project)
                        and query.item_visible(conn, item, request.state.closed_before)):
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
) -> Response:
    """The filterable grid over any item selection — the primary surface.

    With no ``q`` this is one ``query.list_items`` call — it already does all
    the filtering, so the route does none of its own. With ``q``, results
    come from ``search.search_text`` (item hits only; notes are Task 7's view) and
    the other filters narrow that list in :func:`_narrow`.

    A ``q`` that is one item key opens that item, in its own project if the
    selection excludes it; a key that names no item is said so above the results.

    If an unknown item key is passed in the ``under`` filter, render the table
    empty with a message naming the unknown key.
    """
    pasted_key = search.key_in(q or "")
    if pasted_key and (target := search.find_key(conn, pasted_key)):
        return RedirectResponse(
            request.state.project_context["item_url"](target.key), status_code=303
        )
    unknown_under_key: str | None = None
    results_capped: bool = False
    search_limit: int = 20
    try:
        if q:
            hits = search.search_text(conn, q, want_notes=False, limit=search_limit,
                                      project=request.state.project,
                                      closed_before=request.state.closed_before)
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
                project=request.state.project, closed_before=request.state.closed_before,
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
            "under": under, "q": q,
        }.items() if v
    }
    sort_links = {
        column_id: request.state.project_context["project_url"](
            "/table?" + urlencode({**base_params, "sort": column_id}))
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
            "missing_key": pasted_key,  # any found key redirected above
            "results_capped": results_capped,
            "search_limit": search_limit,
        },
    )


def _epic_lanes(conn: sqlite3.Connection, request: Request, under: str | None) -> list[dict]:
    """Keep ancestor context even when the Board is scoped below an epic."""
    scope = items_mod.require_item(conn, under) if under else None
    visible = query.list_items(
        conn, project=request.state.project, closed_before=request.state.closed_before, limit=-1,
    )
    by_id = {item.id: item for item in visible}
    lanes = {}
    for epic in sorted(visible, key=lambda item: (item.path.split("/")[0], item.position, item.id)):
        if epic.kind != "epic":
            continue
        if scope and not (epic.path == scope.path or epic.path.startswith(scope.path + "/")
                          or scope.path.startswith(epic.path + "/")):
            continue
        lanes[epic.id] = {
            "epic": epic, "project": by_id[epic.parent_id], "count": 0,
            "columns": {status: [] for status in query.STATUSES},
        }
    for task in sorted(visible, key=lambda item: (item.position, item.id)):
        if task.kind != "task" or (scope and not task.path.startswith(scope.path + "/")):
            continue
        story = by_id[task.parent_id]
        lane = lanes[story.parent_id]
        meta = {**_dashboard_meta(conn, task), "story": story}
        lane["columns"][task.status].append((task, labels.for_ident(conn, task.key, type_="item"), meta))
        lane["count"] += 1
    return list(lanes.values())


@router.get("/board", response_class=HTMLResponse)
def board(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    under: str | None = None,
    group: str = "flat",
) -> HTMLResponse:
    """The kanban board: one column per status, optionally scoped to a subtree.

    Grouped mode uses one task-only board per epic, keeping ancestor context.
    In flat mode each column is `query.list_items` filtered by that status (and `under`,
    when given), sorted by position — the drag order — with key as the
    tiebreak for items that share a position (new items all default to 0).

    An unknown `under` key renders the board with every column empty and a
    message, matching /table's degrade-don't-500 behaviour for the same case.
    """
    group = "epic" if group == "epic" else "flat"
    unknown_under_key: str | None = None
    columns: dict[str, list[tuple[Item, list[Label], dict[str, str | None]]]] = {
        status: [] for status in query.STATUSES
    }
    scope_overview: dict[str, object] | None = None
    lanes = []
    selected = request.state.project
    scope = under or (selected[0] if len(selected) == 1 else None)
    try:
        if group == "epic":
            lanes = _epic_lanes(conn, request, under)
        else:
            for status in query.STATUSES:
                matched = sorted(
                    query.list_items(conn, status=status, under=under, project=request.state.project,
                                     closed_before=request.state.closed_before),
                    key=lambda it: (it.position, it.key),
                )
                columns[status] = [
                    (it, labels.for_ident(conn, it.key, type_="item"), _dashboard_meta(conn, it))
                    for it in matched
                ]
        if scope and _in_project(items_mod.require_item(conn, scope), request.state.project):
            scope_overview = _scope_overview(conn, scope, request.state.closed_before)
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
            "lanes": lanes,
            "board_group": group,
            "under": under,
            "unknown_under_key": unknown_under_key,
            "scope_overview": scope_overview,
            "scope_key": scope,
            "dashboard_labels": DASHBOARD_LABELS,
        },
    )


@router.get("/hierarchy", response_class=HTMLResponse)
def hierarchy(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    """A complete parent/child tree using the shared project and history filters."""
    children: dict[int | None, list[Item]] = {}
    for item in query.list_items(
        conn, project=request.state.project, closed_before=request.state.closed_before, limit=-1,
    ):
        children.setdefault(item.parent_id, []).append(item)
    for siblings in children.values():
        siblings.sort(key=lambda item: (item.position, item.id))
    projects = sorted(children.get(None, []), key=lambda item: (item.title.lower(), item.key))
    return _page(request, "hierarchy.html", {"projects": projects, "children": children})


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

    return _page(request, "item.html", _item_context(conn, item, request.state.closed_before))


def _item_context(conn: sqlite3.Connection, item: Item, closed_before: str | None) -> dict:
    """Shared detail data for the full page and the independently scoped pane."""
    return {
        "item": item,
        "ancestors": [items_mod.require_item(conn, key) for key in item.path.split("/")[:-1]],
        "children": [child for child in items_mod.children(conn, item.key)
                     if query.item_visible(conn, child, closed_before)],
        "item_labels": labels.for_ident(conn, item.key, type_="item"),
        "history": events.for_item(conn, item.key),
        "item_meta": _dashboard_meta(conn, item),
        "scope_overview": _scope_overview(
            conn, item.key, None if item.kind == "task" else closed_before,
        ),
        "dashboard_labels": DASHBOARD_LABELS,
    }


@router.get("/workspace/items/{key}", response_class=JSONResponse)
def workspace_item(
    request: Request, key: str, conn: sqlite3.Connection = Depends(get_conn),
) -> JSONResponse:
    item = items_mod.get_item(conn, key)
    if item is None:
        raise HTTPException(404, "This item is unavailable.")
    project = items_mod.require_item(conn, item.path.split("/")[0])
    editing = request.query_params.get("edit") == "1"
    context = {
        **project_context(request, conn, project.key),
        "request": request, "item": item, "pane": True, "id_prefix": "workspace-",
        "mode": "edit", "kind": item.kind, "statuses": query.STATUSES,
    }
    if not editing:
        context.update(_item_context(conn, item, request.state.closed_before))
    html = templates.get_template("item_editor_content.html" if editing else "item_content.html").render(context)
    return JSONResponse({
        "key": item.key, "title": item.title,
        "project_key": project.key, "project_title": project.title,
        "project_color": project_color(project.key), "html": html,
    }, headers={"Cache-Control": "no-store"})


@router.get("/items/new", response_class=HTMLResponse)
def item_create_view(
    request: Request, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    """A new project or one valid child kind, with eligible parents only."""
    kind = request.query_params.get("kind", "project")
    if kind not in items_mod.KINDS:
        kind = "project"
    parent_kind = items_mod.PARENT_KINDS.get(kind)
    parents = (
        sorted(query.list_items(conn, kind=parent_kind, project=request.state.project, limit=-1),
               key=lambda item: (item.path, item.key))
        if parent_kind else []
    )
    requested_parent = request.query_params.get("parent")
    selected_parent = requested_parent if any(p.key == requested_parent for p in parents) else None
    return _page(request, "item_editor.html", {
        "mode": "create", "kind": kind, "parent_kind": parent_kind,
        "parents": parents, "selected_parent": selected_parent,
        "statuses": query.STATUSES,
    })


@router.get("/item/{key}/edit", response_class=HTMLResponse)
def item_edit_view(
    request: Request, key: str, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    item = items_mod.get_item(conn, key)
    if item is None or not _in_project(item, request.state.project):
        return _page(request, "404.html", {"key": key}, status_code=404)
    return _page(request, "item_editor.html", {
        "mode": "edit", "item": item, "kind": item.kind, "statuses": query.STATUSES,
    })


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
        {"note": note, "note_labels": labels.for_ident(conn, slug, type_="note"),
         "memory": memory_mod.get(conn, slug)},
    )


@router.get("/charts", response_class=HTMLResponse)
def charts_view(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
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
    filtered = bool(request.state.project) or request.state.closed_before is not None
    visible_keys = json.dumps([item.key for item in query.list_items(
        conn, project=request.state.project, closed_before=request.state.closed_before, limit=-1,
    )]) if filtered else None
    results: list[tuple[charts.ChartConfig, dict[str, object] | None, str | None]] = []
    for cfg in charts.load_all():
        if cfg.error is not None:
            results.append((cfg, None, cfg.error))
            continue
        try:
            if filtered and cfg.source.parent != charts.EXAMPLES_DIR:
                results.append((cfg, None, "Clear project filters and show older completed tasks to view this custom chart."))
                continue
            spec = charts.render(db_path, cfg, {"visible_keys": visible_keys})
        except charts.ChartError as exc:
            results.append((cfg, None, str(exc)))
        else:
            results.append((cfg, spec, None))

    return _page(request, "charts.html", {"charts": results, "chart_filters_active": filtered})
