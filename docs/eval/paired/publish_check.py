"""Fail when private eval material, held-out content or secrets would land in the public tree.

    python3 publish_check.py [PUBLIC_DIR] [--private-root ~/coding/onigiri-eval-private]

Checks the files git would publish (tracked plus untracked, not ignored). With --private-root it
also refuses any public line or file copied from the private archive's heldout/ folder.
Exit 1 lists every finding. Stdlib only.
"""

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

PRIVATE_PATH = re.compile(
    r"(^|/)(results|captures?|transcripts?|runs|heldout|pilot-[^/]*|\.venv|node_modules)/"
    r"|(^|/)(auth\.json|\.?credentials\.json|\.env(\..*)?|schedule\.csv|grades\.(csv|lock)|graders\.csv"
    r"|budget\.json|process\.json|result\.json|stderr\.log|[^/]*\.jsonl|grade\.mjs|reference\.ts"
    r"|two-views\.mjs|saved-edits\.test\.ts|preview\.mjs|pieces\.json|claims[^/]*)$"
)
HELD_OUT = re.compile(r"HELD" r" OUT|^## Evaluator only|^## Other real candidates", re.M)
SECRET = re.compile(  # sk- starts its own token or follows an escape; "task-async-" in Next.js traces is no key
    r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))sk-(ant-)?[A-Za-z0-9_-]{20,}"
    r"|AIza[0-9A-Za-z_-]{30,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|eyJ[\w-]{15,}\.[\w-]{15,}|oni_[\w-]{30,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY"
)
PERSONAL = re.compile(
    r"/(?:Users|home)/[^/\s\"']+|[\w.%+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}|\b(?:\d{1,3}\.){3}\d{1,3}\b"
)
ALLOWED = re.compile(r"^(127\.0\.0\.1|0\.0\.0\.0|.*@example\.(com|org|invalid))$")
SKIP = {".venv", "node_modules", "__pycache__", ".git"}


def public_files(root: Path) -> list[Path]:
    """What git would publish. Outside a repo, every file except local environments."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "."],
            capture_output=True, check=True,
        ).stdout
        return sorted(root / p for p in out.decode().split("\0") if p and (root / p).is_file())
    except (OSError, subprocess.CalledProcessError):
        return sorted(p for p in root.rglob("*") if p.is_file() and not SKIP & set(p.relative_to(root).parts))


def text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def held_out(private_root: Path) -> tuple[set[str], set[str]]:
    """Hashes of held-out files and their distinctive lines."""
    hashes, lines = set(), set()
    for path in (private_root / "heldout").rglob("*"):
        if path.is_file():
            hashes.add(hashlib.sha256(path.read_bytes()).hexdigest())
            lines |= {line.strip() for line in (text(path) or "").splitlines() if len(line.strip()) >= 50}
    return hashes, lines


def findings(root: Path, private_root: Path | None = None) -> list[str]:
    hashes, lines = held_out(private_root) if private_root else (set(), set())
    found = []
    for path in public_files(root):
        name = path.relative_to(root).as_posix()
        if PRIVATE_PATH.search(name):
            found.append(f"{name}: private file type")
        if hashlib.sha256(path.read_bytes()).hexdigest() in hashes:
            found.append(f"{name}: copy of a held-out file")
        body = text(path)
        if body is None:
            continue
        if HELD_OUT.search(body):
            found.append(f"{name}: held-out section marker")
        if SECRET.search(body):
            found.append(f"{name}: secret-like value")
        personal = {m.group() for m in PERSONAL.finditer(body) if not ALLOWED.match(m.group())}
        if personal:
            found.append(f"{name}: home path, email or IP address ({len(personal)})")
        copied = [line for line in lines if line in body]
        if copied:
            found.append(f"{name}: {len(copied)} line(s) copied from held-out material")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("public", nargs="?", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--private-root", type=Path)
    args = parser.parse_args()
    found = findings(args.public.resolve(), args.private_root)
    for line in found:
        print(line)
    print(f"{len(found)} finding(s)." if found else "Clean: nothing private, held out or secret-like.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
