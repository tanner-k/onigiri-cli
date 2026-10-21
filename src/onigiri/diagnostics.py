"""Read-only installation and store diagnostics."""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import onigiri

from onigiri import config, db


def _absolute(path: Path) -> Path:
    return path.expanduser().absolute()


def _package_version() -> str | None:
    try:
        return importlib.metadata.version("onigiri-cli")
    except importlib.metadata.PackageNotFoundError:
        return None


def _redact(identity: str) -> str:
    """Remove credentials and query strings from a stored remote identity."""
    parsed = urlsplit(identity)
    if parsed.scheme:
        authority = parsed.netloc.rsplit("@", 1)[-1]
        return urlunsplit((parsed.scheme, authority, parsed.path, "", ""))
    if not identity.startswith("/") and "@" in identity:
        return identity.rsplit("@", 1)[1].split("?", 1)[0].split("#", 1)[0]
    return identity


def _repository(identity: str, repo_path: str) -> dict[str, object]:
    path = Path(repo_path)
    result: dict[str, object] = {"identity": _redact(identity), "path": repo_path}
    try:
        if not path.is_dir():
            return result | {"status": "missing", "readable": None, "writable": None,
                             "accessible": None}
        readable = os.access(path, os.R_OK)
        writable = os.access(path, os.W_OK)
        accessible = os.access(path, os.X_OK)
    except OSError:
        return result | {"status": "inaccessible", "readable": False, "writable": False,
                         "accessible": False}
    return result | {
        "status": "resolved" if readable and accessible else "inaccessible",
        "readable": readable,
        "writable": writable,
        "accessible": accessible,
    }


def _checkout(package: Path) -> dict[str, object]:
    candidate = package.parent.parent
    source_package = candidate / "src" / "onigiri"
    if (candidate / ".git").exists() and source_package.resolve() == package.resolve():
        return {"path": str(candidate), "version": onigiri.__version__, "matches_package": True}
    return {"path": None, "version": None, "matches_package": False}


def _store(path: Path) -> tuple[dict[str, object], list[dict[str, object]]]:
    report: dict[str, object] = {
        "path": str(path),
        "status": "missing",
        "schema_version": None,
        "readable": None,
        "writable": None,
    }
    try:
        path.stat()
    except FileNotFoundError:
        return report, []
    except OSError as exc:
        report.update(status="inaccessible", readable=False, error=str(exc))
        return report, []

    report["writable"] = os.access(path, os.W_OK)
    try:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    except (OSError, sqlite3.Error) as exc:
        report.update(status="inaccessible", readable=False, error=str(exc))
        return report, []
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        report["schema_version"] = version
        report["readable"] = True
        report["status"] = (
            "current" if version == db.SCHEMA_VERSION
            else "older" if version < db.SCHEMA_VERSION else "newer"
        )
        if version != db.SCHEMA_VERSION:
            return report, []
        try:
            rows = conn.execute("SELECT identity, path FROM repo ORDER BY path").fetchall()
        except sqlite3.Error as exc:
            report["repositories_error"] = str(exc)
            return report, []
        return report, [_repository(identity, repo_path) for identity, repo_path in rows]
    except sqlite3.Error as exc:
        report.update(status="inaccessible", readable=False, error=str(exc))
        return report, []
    finally:
        conn.close()


def report() -> dict[str, object]:
    """Describe the current installation and store without changing either."""
    package = Path(onigiri.__file__).resolve().parent
    executable = shutil.which("oni")
    store, repositories = _store(_absolute(config.home()) / "onigiri.db")
    invocation = Path(sys.argv[0]).resolve()
    candidate = Path(executable).resolve() if executable else None
    if store["status"] == "current" and "repositories_error" not in store:
        repositories_status = "available"
    elif store["status"] in ("older", "newer"):
        repositories_status = "unavailable_schema"
    else:
        repositories_status = "unavailable_store"
    return {
        "invocation": {"path": str(invocation)},
        "executable": {
            "path": str(candidate) if candidate else None,
            "version": None,
            "matches_invocation": candidate == invocation if candidate else None,
        },
        "package": {"path": str(package), "version": onigiri.__version__},
        "checkout": _checkout(package),
        "store": store,
        "repositories": repositories,
        "repositories_status": repositories_status,
    }
