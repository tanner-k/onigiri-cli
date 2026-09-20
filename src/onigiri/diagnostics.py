"""Read-only installation and store diagnostics."""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import sqlite3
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
    if parsed.scheme and parsed.netloc:
        return urlunsplit((parsed.scheme, parsed.hostname or "", parsed.path, "", ""))
    if not identity.startswith("/") and "@" in identity:
        return identity.rsplit("@", 1)[1]
    return identity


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
        return report, [
            {
                "identity": _redact(identity),
                "path": repo_path,
                "status": "resolved" if Path(repo_path).is_dir() else "missing",
            }
            for identity, repo_path in rows
        ]
    except sqlite3.Error as exc:
        report.update(status="inaccessible", readable=False, error=str(exc))
        return report, []
    finally:
        conn.close()


def report() -> dict[str, object]:
    """Describe the current installation and store without changing either."""
    checkout = Path(__file__).resolve().parents[2]
    package = Path(onigiri.__file__).resolve().parent
    executable = shutil.which("oni")
    store, repositories = _store(_absolute(config.home()) / "onigiri.db")
    return {
        "executable": {
            "path": str(Path(executable).resolve()) if executable else None,
            "version": _package_version(),
        },
        "package": {"path": str(package), "version": _package_version()},
        "checkout": {
            "path": str(checkout),
            "version": onigiri.__version__,
            "matches_package": package.parent == checkout / "src",
        },
        "store": store,
        "repositories": repositories,
    }
