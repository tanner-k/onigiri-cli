"""Make one capture's fresh, isolated copy: a workspace plus empty store, home and temp folders.

    python3 prep.py SEED DEST --arm md --handoff HANDOFF.md
    python3 prep.py SEED DEST --arm oni

SEED is a frozen, sanitized export of tracked files. prep copies it to DEST/ws, starts an empty
git repository there with no history, and creates DEST/store, DEST/home and DEST/tmp. It refuses a
seed with git history, credential files, secret-like values or links that leave the seed, and a
workspace that guard.check_workspace rejects. Build the Onigiri arm's record afterwards through the
oni CLI with ONIGIRI_HOME pointed at DEST/store. Dependencies are restored separately.
"""

import argparse
import os
import shutil
import subprocess
from pathlib import Path

import guard
from publish_check import SECRET

CREDENTIALS = {"auth.json", ".credentials.json", "credentials.json", ".env"}
UNSCANNED = {"node_modules", ".venv"}


def seed_problems(seed: Path) -> list[str]:
    problems, root = [], seed.resolve()
    for folder, dirs, files in os.walk(seed):
        here = Path(folder)
        if ".git" in dirs or ".git" in files:
            problems.append(f"{here.relative_to(seed) / '.git'}: git history; export tracked files only")
        dirs[:] = [d for d in dirs if d not in UNSCANNED and d != ".git"]
        for name in files + [d for d in dirs if (here / d).is_symlink()]:
            path, rel = here / name, (here / name).relative_to(seed)
            if path.is_symlink() and not path.resolve().is_relative_to(root):
                problems.append(f"{rel}: link leaves the seed")
            elif name == ".onigiri.toml":
                problems.append(f"{rel}: remove it from agent seeds (Tanner, 2026-12-13); grading copies keep it")
            elif name in CREDENTIALS or name.startswith(".env."):
                problems.append(f"{rel}: credential file")
            elif path.is_file() and not path.is_symlink():
                try:
                    body = path.read_text(encoding="utf-8")
                    if SECRET.search(body):
                        problems.append(f"{rel}: secret-like value")
                    if guard.ONIGIRI.search(body):
                        problems.append(f"{rel}: mentions Onigiri; strip it from agent seeds (Tanner, 2026-12-13)")
                except (UnicodeDecodeError, OSError):
                    pass
    return problems


def prepare(seed: Path, dest: Path, arm: str, handoff: Path | None = None, real=None) -> dict[str, Path]:
    problems = seed_problems(seed) if seed.is_dir() else ["seed must be a directory"]
    if arm == "md" and handoff is None:
        problems.append("the Markdown arm needs --handoff")
    if arm == "oni" and handoff is not None:
        problems.append("the Onigiri arm reads its record from the store, not a handoff file")
    if problems:
        raise SystemExit("Refusing to prepare:\n- " + "\n- ".join(problems))
    dest.mkdir(mode=0o700)  # Fresh copies only.
    workspace = dest / "ws"
    shutil.copytree(seed, workspace, symlinks=True)
    for name in ("store", "home", "tmp"):
        (dest / name).mkdir(mode=0o700)
    if handoff:
        shutil.copyfile(handoff, workspace / "HANDOFF.md")
    clean = {"PATH": os.defpath, "HOME": str(dest / "home"), "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "init", "--quiet", "--template=", str(workspace)], env=clean, check=True)
    problems = guard.check_workspace(workspace, real)
    if problems:
        raise SystemExit("Prepared workspace failed the guard:\n- " + "\n- ".join(problems))
    return {"workspace": workspace, "ONIGIRI_HOME": dest / "store", "HOME": dest / "home", "TMPDIR": dest / "tmp"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("seed", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--arm", choices=("md", "oni"), required=True)
    parser.add_argument("--handoff", type=Path)
    args = parser.parse_args()
    paths = prepare(args.seed, args.dest, args.arm, args.handoff)
    print(f"--workspace {paths['workspace']} --set ONIGIRI_HOME={paths['ONIGIRI_HOME']}")


if __name__ == "__main__":
    main()
