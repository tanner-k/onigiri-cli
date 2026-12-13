"""Blind grading: random IDs, a packet without usage or arms, and grades locked before usage shows.

Stdlib only, Python 3.12+. Runs no model.
"""

import csv
import hashlib
import json
import shutil
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

GRADES = ("gate", "build", "hidden", "regression", "quality", "critical", "pieces", "grader", "notes")
GRADER_FIELDS = ("grader", "kind", "model", "input_tokens", "output_tokens", "notes")
CHECKS = ("gate", "build", "hidden")


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict], fields: tuple[str, ...] | list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(rows)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def piece_errors(expected: list[str], listed: list[str]) -> list[str]:
    """Invented, duplicated or dropped physical pieces. Each one is a critical error.

    `listed` holds the pieces an answer says exist, one entry per piece as the answer counts
    them, mapped by the grader to answer-key IDs (`?label` for anything not in the key).
    """
    counts = Counter(listed)
    errors = [f"invented {p}" for p in counts if p not in expected]
    errors += [f"duplicated {p}" for p, n in counts.items() if n > 1 and p in expected]
    errors += [f"dropped {p}" for p in expected if p not in counts]
    return errors


def final_text(capture: Path, cli: str) -> str | None:
    """The agent's last message, without usage, model or timing."""
    try:
        raw = (capture / "result.json").read_bytes()
    except FileNotFoundError:
        return None
    if cli != "codex":
        try:
            result = json.loads(raw)
        except ValueError:
            return None
        return result.get("result") if isinstance(result, dict) and isinstance(result.get("result"), str) else None
    text = None
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if event.get("type") == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
            text = item.get("text") if isinstance(item.get("text"), str) else text
    return text


def blind(root: Path, out: Path, rows: list[dict], cli: str) -> int:
    """Write one folder per captured random ID: the answer and the operator's `blind/` files."""
    out.mkdir(mode=0o700)  # A new folder only, so nothing private is mixed in.
    count = 0
    for row in rows:
        capture = root / row["id"]
        if not (capture / "process.json").exists():
            continue
        dest = out / row["id"]
        shared = capture / "blind"
        if shared.is_dir():
            shutil.copytree(shared, dest, symlinks=False)
        else:
            dest.mkdir()
        text = final_text(capture, cli)
        (dest / "answer.md").write_text(text if text else "(no final message was captured)\n", encoding="utf-8")
        count += 1
    shutil.copyfile(root / "grades.csv", out / "grades.csv")
    return count


def grade_problems(grade: dict[str, str], phase: str, captured: bool) -> list[str]:
    who = grade["id"]
    if not captured:
        filled = [k for k in GRADES if grade.get(k)]
        return [f"{who}: not captured, so leave its grades blank ({', '.join(filled)})"] if filled else []
    problems = []
    if not grade.get("grader"):
        problems.append(f"{who}: name the grader")
    if grade.get("quality") not in ("0", "1", "2", "3", "4"):
        problems.append(f"{who}: quality must be 0-4")
    if grade.get("critical") not in ("yes", "no"):
        problems.append(f"{who}: critical must be yes or no")
    if phase == "change":
        problems += [f"{who}: {k} must be pass or fail" for k in CHECKS if grade.get(k) not in ("pass", "fail")]
        if grade.get("regression") not in ("yes", "no"):
            problems.append(f"{who}: regression must be yes or no")
    return problems


def grader_problems(graders: list[dict[str, str]], used: set[str]) -> list[str]:
    known = {g["grader"]: g for g in graders}
    problems = [f"grader {name} is missing from graders.csv" for name in sorted(used - set(known))]
    for name, g in known.items():
        if g.get("kind") not in ("test", "human", "llm"):
            problems.append(f"grader {name}: kind must be test, human or llm")
        elif g["kind"] == "llm" and not (
            g.get("model") and g.get("input_tokens", "").isdigit() and g.get("output_tokens", "").isdigit()
        ):
            problems.append(f"grader {name}: an LLM grader needs its model and input/output token counts")
    return problems


def lock(root: Path, rows: list[dict], answer_key: Path | None) -> int:
    """Validate every grade, apply the piece rule, then freeze the sheets by hash."""
    if (root / "grades.lock").exists():
        raise SystemExit("Grades are already locked. Start a new series to regrade.")
    grades = read_csv(root / "grades.csv")
    by_id = {r["id"]: r for r in rows}
    key = json.loads(answer_key.read_text(encoding="utf-8")) if answer_key else {}
    problems = []
    if sorted(g["id"] for g in grades) != sorted(by_id):
        problems.append("grades.csv IDs must match the schedule exactly once")
    found: dict[str, list[str]] = {}
    for grade in grades:
        row = by_id.get(grade["id"])
        if row is None:
            continue
        captured = (root / row["id"] / "process.json").exists()
        problems += grade_problems(grade, row["phase"], captured)
        expected = key.get(row["job"], {}).get(row["phase"]) if captured else None
        if expected is None:
            continue
        listed = [p.strip() for p in grade.get("pieces", "").split(";") if p.strip()]
        if not listed:
            problems.append(f"{grade['id']}: list the physical pieces the answer relies on")
            continue
        errors = piece_errors(list(expected), listed)
        if errors:
            found[grade["id"]] = errors
            note = f"piece errors: {', '.join(errors)}"
            grade.update(critical="yes", notes=f"{grade['notes']} | {note}" if grade.get("notes") else note)
    graders = read_csv(root / "graders.csv")
    problems += grader_problems(graders, {g["grader"] for g in grades if g.get("grader")})
    if problems:
        raise SystemExit("Cannot lock grades:\n- " + "\n- ".join(problems[:30]))
    write_csv(root / "grades.csv", grades, list(grades[0]))
    record = {
        "locked_at": datetime.now(UTC).isoformat(),
        "grades_sha256": sha256(root / "grades.csv"),
        "graders_sha256": sha256(root / "graders.csv"),
        "answer_key_sha256": sha256(answer_key) if answer_key else None,
        "piece_errors": found,
    }
    (root / "grades.lock").write_text(json.dumps(record, indent=2) + "\n")
    return len(grades)


def lock_problems(root: Path) -> list[str]:
    """Usage and savings stay hidden unless the locked sheets are unchanged."""
    try:
        record = json.loads((root / "grades.lock").read_text())
    except (FileNotFoundError, ValueError):
        return ["grades are not locked yet: grade blind, then run `track.py lock`"]
    if record.get("grades_sha256") != sha256(root / "grades.csv") or record.get("graders_sha256") != sha256(
        root / "graders.csv"
    ):
        return ["grades.csv or graders.csv changed after locking"]
    return []
