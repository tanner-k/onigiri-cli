"""HTML page routes. Tasks 4-8 fill this out one view at a time.

For now: the summary page, so `create_app` has something to route to.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from onigiri import query
from onigiri.web.app import get_conn, templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def index(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    """The summary page: every project, so there's somewhere to click into."""
    projects = query.list_items(conn, kind="project")
    return templates.TemplateResponse(
        request, "index.html", {"projects": projects}
    )
