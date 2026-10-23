"""Store builders shared by the evaluation tests (the ``snapshot`` fixture is in conftest)."""

from pathlib import Path

from onigiri import cli


def oni(*argv: str) -> None:
    assert cli.main(list(argv)) == 0, argv


def seed() -> None:
    """AUTH (epic, story, task, a linked note, a decision), BILL, and an empty project."""
    oni("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    oni("add", "--kind", "project", "--title", "Billing", "--slug", "BILL")
    oni("add", "--kind", "project", "--title", "Empty", "--slug", "EMPTY")
    oni("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    oni("add", "--kind", "story", "--title", "session expiry", "--parent", "AUTH-1")
    oni("add", "--kind", "task", "--title", "wire expiry", "--parent", "AUTH-2")
    oni("add", "--kind", "epic", "--title", "launch", "--parent", "BILL")
    oni("add", "--kind", "story", "--title", "session billing", "--parent", "BILL-1")
    oni("note", "new", "--title", "Rotation notes", "--body", "rotate tokens")
    oni("link", "rotation-notes", "documents", "AUTH-2")
    oni("memory", "record", "--project", "AUTH", "--kind", "decision",
        "--title", "Rotate refresh tokens", "--excerpt", "ship it", "--session", "S1")


def freeze(tmp_path: Path) -> Path:
    snap = tmp_path / "snap.db"
    oni("backup", str(snap))
    return snap
