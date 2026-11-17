"""Authenticated transport for the desktop's owned interactive terminals."""
from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from onigiri import items, query, repos
from onigiri.web.app import get_conn


def _manager(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> Any:
    # The connection dependency also refuses a schema changed under this app.
    manager = request.app.state.agent_sessions
    if manager is None:
        raise HTTPException(404, "Agent terminals are available in the desktop app")
    return manager


Manager = Annotated[Any, Depends(_manager)]
router = APIRouter(prefix="/api/sessions", dependencies=[Depends(_manager)])


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Launch(Body):
    item_key: str = Field(min_length=1, max_length=128)
    provider: Literal["claude", "codex", "shell"]
    cwd: str | None = Field(default=None, max_length=4096)
    prompt: str = Field(default="", max_length=16000)
    task_key: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def shell_has_no_opening_request(self):
        if self.provider == 'shell' and self.prompt:
            raise ValueError('Opening requests are not supported for a shell.')
        return self


class Input(Body):
    data: str = Field(max_length=65536)


class Resize(Body):
    cols: StrictInt = Field(ge=2, le=500)
    rows: StrictInt = Field(ge=2, le=200)


class Focus(Body):
    task_key: str | None = Field(default=None, max_length=128)


def _call(operation, *args, status_code: int = 200, **kwargs) -> JSONResponse:
    try:
        result = operation(*args, **kwargs)
    except KeyError as exc:
        return JSONResponse({"error": f"Not found: {exc.args[0]}"}, status_code=404,
                            headers={"Cache-Control": "no-store"})
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422,
                            headers={"Cache-Control": "no-store"})
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409,
                            headers={"Cache-Control": "no-store"})
    return JSONResponse(result if result is not None else {"ok": True},
                        status_code=status_code, headers={"Cache-Control": "no-store"})


def session_options(conn: sqlite3.Connection, scope: str | None = None,
                    project: query.ProjectScope = None) -> list[dict]:
    selected = query.list_items(conn, under=scope, project=project, limit=-1)
    if scope:
        selected.insert(0, items.require_item(conn, scope))
    result = []
    for item in selected:
        repo = repos.repo_for_item(conn, item.key)
        result.append({"key": item.key, "title": item.title, "kind": item.kind,
                       "path": item.path, "repo_path": repo.path if repo else None})
    return sorted(result, key=lambda item: item["path"])


@router.get("/capabilities")
def capabilities(manager: Manager) -> JSONResponse:
    return _call(manager.capabilities)


@router.get("/options")
def options(manager: Manager, scope: str | None = None,
            conn: sqlite3.Connection = Depends(get_conn)) -> JSONResponse:
    return _call(lambda: {"items": session_options(conn, scope)})


@router.get("")
def list_sessions(manager: Manager, scope: str | None = None) -> JSONResponse:
    return _call(lambda: {"sessions": manager.list(scope=scope)})


@router.post("")
def launch(body: Launch, manager: Manager) -> JSONResponse:
    return _call(manager.create, body.item_key, body.provider, cwd=body.cwd,
                 prompt=body.prompt, task_key=body.task_key, status_code=201)


@router.get("/{session_id}")
def get(session_id: str, manager: Manager) -> JSONResponse:
    return _call(manager.get, session_id)


@router.get("/{session_id}/output")
def output(session_id: str, manager: Manager,
           after: Annotated[int, Query(ge=0)] = 0) -> JSONResponse:
    return _call(manager.output, session_id, after=after)


@router.post("/{session_id}/input")
def terminal_input(session_id: str, body: Input, manager: Manager) -> JSONResponse:
    return _call(manager.write, session_id, body.data)


@router.post("/{session_id}/resize")
def resize(session_id: str, body: Resize, manager: Manager) -> JSONResponse:
    return _call(manager.resize, session_id, body.cols, body.rows)


@router.post("/{session_id}/stop")
def stop(session_id: str, body: Body, manager: Manager) -> JSONResponse:
    return _call(manager.stop, session_id)


@router.post("/{session_id}/resume")
def resume(session_id: str, body: Body, manager: Manager) -> JSONResponse:
    return _call(manager.resume, session_id)


@router.post("/{session_id}/focus")
def focus(session_id: str, body: Focus, manager: Manager) -> JSONResponse:
    return _call(manager.focus, session_id, body.task_key)
