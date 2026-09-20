import json
import sqlite3

import pytest

from onigiri import cli, config, db, diagnostics


def test_doctor_reports_a_missing_store_without_creating_it(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))

    assert cli.main(["doctor", "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["store"]["status"] == "missing"
    assert report["store"]["schema_version"] is None
    assert not (tmp_path / "home").exists()


@pytest.mark.parametrize(("version", "status"), [(2, "older"), (4, "newer")])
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
    }]
    assert "token" not in payload and "secret" not in payload and "nope" not in payload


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
