import sqlite3

from fastmcp.exceptions import ToolError
from onigiri import items
from pydantic import ValidationError

from .store import StoreUnavailable

MESSAGES = {
    "invalid_input": "Use the tool's listed arguments and their declared types and bounds.",
    "not_found": "The item was not found. Search or list items for its key.",
    "invalid_parent": "Choose an existing story as the parent.",
    "revision_conflict": "Read the item again and reconsider the requested change.",
    "item_claimed": "The item has a claim. Resolve it through the owning local workflow before editing.",
    "completion_refused": "Current evidence or blockers prevent completion. Inspect the item and record an appropriate check through the CLI.",
    "store_busy": "The store is busy. Wait, read the current state, then reconsider the operation.",
    "create_conflict": "Concurrent creation conflicted. Search for the intended result before choosing whether to retry.",
    "store_unavailable": str(StoreUnavailable()),
    "result_too_large": "Narrow the list or search, or use the local CLI for full item text.",
    "internal_error": "The request could not be completed. Check the local service logs and verify the current state before repeating a write.",
    "tool_unavailable": "The requested tool is unavailable.",
}

FIELD_MESSAGES = {
    "text": "text must be a nonblank string of at most 1,000 characters.",
    "search_limit": "limit must be an integer from 1 through 25.",
    "task_limit": "limit must be an integer from 1 through 50.",
    "key": "key must be a nonblank string of at most 128 characters.",
    "under": "under must be a project, epic or story key of at most 128 characters, or null.",
    "parent_key": "parent_key must be a nonblank story key of at most 128 characters.",
    "title": "title must be a nonblank string of at most 240 characters.",
    "body": "body must be a string of at most 8,192 characters.",
    "due": "due must be null or a calendar date in YYYY-MM-DD format.",
    "status": "status must be backlog, working, waiting, done or dropped.",
    "expected_revision": "expected_revision must be an integer from 1 through 9,223,372,036,854,775,807.",
}

TOOL_ARGUMENTS = {
    "search_items": {"text", "limit"},
    "list_tasks": {"under", "status", "limit"},
    "get_item": {"key"},
    "add_task": {"parent_key", "title", "body", "due"},
    "capture_note": {"title", "body"},
    "set_status": {"key", "status", "expected_revision"},
}

CREATE_COLLISIONS = {
    "add_task": "UNIQUE constraint failed: item.key",
    "capture_note": "UNIQUE constraint failed: note.slug",
}


class RequestFailure(ToolError):
    def __init__(self, code: str, *, message: str | None = None, exception_type: str | None = None) -> None:
        self.code = code
        self.message = message or MESSAGES[code]
        self.exception_type = exception_type
        super().__init__(self.message)


def validation_failure(tool: str, exc: Exception) -> RequestFailure:
    detail = exc if isinstance(exc, ValidationError) else exc.__cause__
    if isinstance(detail, ValidationError):
        for error in detail.errors(include_input=False, include_context=False, include_url=False):
            field, *_ = error["loc"] or (None,)
            if field in TOOL_ARGUMENTS.get(tool, ()):
                if field == "limit":
                    field = "search_limit" if tool == "search_items" else "task_limit"
                return RequestFailure("invalid_input", message=FIELD_MESSAGES[field])
    return RequestFailure("invalid_input")


def storage_failure(tool: str, exc: Exception) -> RequestFailure:
    if isinstance(exc, RequestFailure):
        return exc
    if isinstance(exc, items.RevisionConflict):
        return RequestFailure("revision_conflict")
    if isinstance(exc, items.ClaimError):
        return RequestFailure("item_claimed")
    if isinstance(exc, items.DoneGateError):
        return RequestFailure("completion_refused")
    if isinstance(exc, KeyError) and exc.args and str(exc.args[0]).startswith("no item with key "):
        return RequestFailure("not_found")
    if isinstance(exc, (StoreUnavailable, OSError)):
        return RequestFailure("store_unavailable")
    if isinstance(exc, sqlite3.Error):
        failure = sqlite_failure(tool, exc)
        if failure is not None:
            return failure
    return RequestFailure("internal_error", exception_type=type(exc).__name__)


def sqlite_failure(tool: str, exc: sqlite3.Error) -> RequestFailure | None:
    code = getattr(exc, "sqlite_errorcode", 0)
    primary = code & 0xFF
    if primary in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return RequestFailure("store_busy")
    if primary in {
        sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT,
        sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_SCHEMA,
    } or str(exc).startswith(("no such table: ", "no such column: ")):
        return RequestFailure("store_unavailable")
    if code == sqlite3.SQLITE_CONSTRAINT_TRIGGER and tool == "add_task" and str(exc) == "invalid parent for kind":
        return RequestFailure("invalid_parent")
    if code == sqlite3.SQLITE_CONSTRAINT_UNIQUE and str(exc) == CREATE_COLLISIONS.get(tool):
        return RequestFailure("create_conflict")
    if code == sqlite3.SQLITE_CONSTRAINT_CHECK and str(exc).startswith("CHECK constraint failed: status IN"):
        return RequestFailure("invalid_input", message=FIELD_MESSAGES["status"])
    return None
