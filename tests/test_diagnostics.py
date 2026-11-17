import json
import sqlite3
import sys
from pathlib import Path

import pytest

from onigiri import cli, config, db, diagnostics


@pytest.mark.parametrize(
    ("identity", "expected"),
    [
        (
            "https://token:secret@example.test:8443/org/repo.git?access_token=nope#fragment",
            "https://example.test:8443/org/repo.git",
        ),
        (
            "ssh://token:secret@[2001:db8::1]:2222/org/repo.git?access_token=nope#fragment",
            "ssh://[2001:db8::1]:2222/org/repo.git",
        ),
        (
            "git@github.example:org/repo.git?access_token=secret#fragment",
            "github.example:org/repo.git",
        ),
    ],
)
def test_redact_preserves_ports_and_removes_credentials_and_suffixes(
    identity: str, expected: str
) -> None:
    redacted = diagnostics._redact(identity)

    assert redacted == expected
    assert "token" not in redacted
    assert "secret" not in redacted
    assert "nope" not in redacted
    assert "fragment" not in redacted


def test_doctor_reports_a_missing_store_without_creating_it(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))

    assert cli.main(["doctor", "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["store"]["status"] == "missing"
    assert report["store"]["schema_version"] is None
    assert not (tmp_path / "home").exists()


@pytest.mark.parametrize(
    ("version", "status"),
    [(db.SCHEMA_VERSION - 1, "older"), (db.SCHEMA_VERSION + 1, "newer")],
)
def test_doctor_reports_noncurrent_store_without_modifying_it(
    tmp_path, monkeypatch, capsys, version: int, status: str
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    path = home / "onigiri.db"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.close()
    before = path.read_bytes()
    monkeypatch.setenv("ONIGIRI_HOME", str(home))

    assert cli.main(["doctor", "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["store"]["status"] == status
    assert report["store"]["schema_version"] == version
    assert path.read_bytes() == before


def test_doctor_resolves_repositories_without_exposing_remote_credentials(
    tmp_path, monkeypatch, capsys
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    path = home / "onigiri.db"
    conn = db.connect(path)
    db.init_schema(conn)
    repo = tmp_path / "repo"
    repo.mkdir()
    conn.execute(
        "INSERT INTO repo (identity, path, added_at) VALUES (?, ?, ?)",
        ("https://token:secret@example.test/org/repo.git?access_token=nope", str(repo), "now"),
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("ONIGIRI_HOME", str(home))

    assert cli.main(["doctor", "--json"]) == 0

    payload = capsys.readouterr().out
    report = json.loads(payload)
    assert report["repositories"] == [{
        "identity": "https://example.test/org/repo.git",
        "path": str(repo),
        "status": "resolved",
        "readable": True,
        "writable": True,
        "accessible": True,
    }]
    assert "token" not in payload and "secret" not in payload and "nope" not in payload


def test_doctor_redacts_file_remote_query_and_fragment(tmp_path, monkeypatch, capsys) -> None:
    home = tmp_path / "home"
    home.mkdir()
    path = home / "onigiri.db"
    conn = db.connect(path)
    db.init_schema(conn)
    repo = tmp_path / "repo"
    repo.mkdir()
    conn.execute(
        "INSERT INTO repo (identity, path, added_at) VALUES (?, ?, ?)",
        ("file://token:secret@localhost/repo?access_token=secret#fragment", str(repo), "now"),
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("ONIGIRI_HOME", str(home))

    assert cli.main(["doctor", "--json"]) == 0

    payload = capsys.readouterr().out
    assert json.loads(payload)["repositories"][0]["identity"] == "file://localhost/repo"
    assert "secret" not in payload and "fragment" not in payload


def test_report_keeps_path_candidate_version_unknown_and_reports_mismatch(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics.shutil, "which", lambda _: "/stale/bin/oni")
    monkeypatch.setattr(sys, "argv", ["/active/bin/oni"])
    monkeypatch.setattr(sys, "executable", "/active/bin/python")
    monkeypatch.setenv("ONIGIRI_HOME", "/tmp/isolated-onigiri-home")

    report = diagnostics.report()

    assert report["invocation"]["path"] == "/active/bin/oni"
    assert report["package"]["version"] == diagnostics.onigiri.__version__
    assert report["executable"] == {
        "path": "/stale/bin/oni",
        "version": None,
        "matches_invocation": False,
    }


def test_report_does_not_claim_a_wheel_install_is_a_checkout(monkeypatch, tmp_path) -> None:
    package = tmp_path / "site-packages" / "onigiri"
    package.mkdir(parents=True)
    module = package / "diagnostics.py"
    module.touch()
    monkeypatch.setattr(diagnostics, "__file__", str(module))
    monkeypatch.setattr(diagnostics.onigiri, "__file__", str(package / "__init__.py"))
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))

    report = diagnostics.report()

    assert report["checkout"] == {"path": None, "version": None, "matches_package": False}


def test_report_recognizes_checkout_containing_the_loaded_package(monkeypatch, tmp_path) -> None:
    checkout = tmp_path / "checkout"
    package = checkout / "src" / "onigiri"
    package.mkdir(parents=True)
    (checkout / ".git").mkdir()
    module = package / "diagnostics.py"
    module.touch()
    monkeypatch.setattr(diagnostics, "__file__", str(module))
    monkeypatch.setattr(diagnostics.onigiri, "__file__", str(package / "__init__.py"))
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))

    report = diagnostics.report()

    assert report["checkout"] == {
        "path": str(checkout),
        "version": diagnostics.onigiri.__version__,
        "matches_package": True,
    }


def test_doctor_reports_repository_access_permissions(tmp_path, monkeypatch, capsys) -> None:
    home = tmp_path / "home"
    home.mkdir()
    path = home / "onigiri.db"
    conn = db.connect(path)
    db.init_schema(conn)
    repo = tmp_path / "repo"
    repo.mkdir()
    conn.execute(
        "INSERT INTO repo (identity, path, added_at) VALUES (?, ?, ?)",
        ("ssh://example.test/repo", str(repo), "now"),
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("ONIGIRI_HOME", str(home))
    real_access = diagnostics.os.access

    def access(candidate, mode):
        if Path(candidate) == repo:
            return False
        return real_access(candidate, mode)

    monkeypatch.setattr(diagnostics.os, "access", access)

    assert cli.main(["doctor", "--json"]) == 0

    repository = json.loads(capsys.readouterr().out)["repositories"][0]
    assert repository["status"] == "inaccessible"
    assert repository["readable"] is False
    assert repository["accessible"] is False


@pytest.mark.parametrize("version", [db.SCHEMA_VERSION - 1, db.SCHEMA_VERSION + 1])
def test_doctor_explains_when_schema_prevents_repository_inspection(
    tmp_path, monkeypatch, capsys, version: int
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    path = home / "onigiri.db"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.close()
    monkeypatch.setenv("ONIGIRI_HOME", str(home))

    assert cli.main(["doctor", "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["repositories"] == []
    assert report["repositories_status"] == "unavailable_schema"


def test_doctor_reports_an_inaccessible_store(tmp_path, monkeypatch, capsys) -> None:
    home = tmp_path / "home"
    home.mkdir()
    path = home / "onigiri.db"
    path.touch()
    monkeypatch.setenv("ONIGIRI_HOME", str(home))

    def deny(*args, **kwargs):
        raise sqlite3.OperationalError("permission denied")

    monkeypatch.setattr(diagnostics.sqlite3, "connect", deny)

    assert cli.main(["doctor", "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["store"]["status"] == "inaccessible"
    assert report["store"]["readable"] is False
