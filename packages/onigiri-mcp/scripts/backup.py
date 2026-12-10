"""Create and retain verified daily snapshots of an existing Onigiri store."""

import argparse
from datetime import UTC, datetime
import fcntl
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

DAILY_NAME = re.compile(r"onigiri-daily-[0-9]{8}T[0-9]{12}Z[.]db")


class BackupError(Exception):
    """Fixed diagnostic safe to write to the job log."""


def positive_int(value: str) -> int:
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("keep must be a positive integer")
    return count


def run_backup(oni: Path, source_home: Path, destination: Path, keep: int) -> Path:
    if not oni.is_absolute() or not oni.is_file() or not os.access(oni, os.X_OK):
        raise BackupError("--oni must be an absolute path to an executable file.")
    if not source_home.is_dir() or not (source_home / "onigiri.db").is_file():
        raise BackupError("--source-home must contain an existing onigiri.db.")
    if not destination.exists():
        raise BackupError("--destination must be an existing private backup directory.")
    info = destination.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.getuid():
        raise BackupError("--destination must be a current-user directory with mode 0700.")
    if destination.resolve() == source_home.resolve():
        raise BackupError("Use a backup directory separate from the source home.")

    lock_fd = os.open(destination / ".onigiri-daily.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError("A backup is already running.") from None

        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = destination / f"onigiri-daily-{timestamp}.db"
        with TemporaryDirectory(prefix=".onigiri-daily-", dir=destination) as staging:
            staged = Path(staging) / target.name
            result = subprocess.run(
                [oni, "backup", staged, "--json", "--actor", "agent:onigiri-mcp-backup"],
                env={**os.environ, "ONIGIRI_HOME": str(source_home.resolve())},
                capture_output=True,
                umask=0o077,
                check=False,
            )
            if result.returncode or staged.is_symlink() or not staged.is_file():
                raise BackupError("Onigiri could not create a verified backup.")
            # Publish only a validated snapshot, without replacing any existing file.
            os.link(staged, target)

        try:
            previous = sorted(
                (
                    entry for entry in destination.iterdir()
                    if entry != target and DAILY_NAME.fullmatch(entry.name)
                    and not entry.is_symlink() and entry.is_file()
                ),
                reverse=True,
            )
            for expired in previous[keep - 1:]:
                expired.unlink()
        except OSError:
            raise BackupError("The new backup was saved, but retention could not finish.") from None
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oni", type=Path, required=True)
    parser.add_argument("--source-home", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--keep", type=positive_int, default=14)
    args = parser.parse_args()
    try:
        target = run_backup(args.oni, args.source_home, args.destination.absolute(), args.keep)
    except BackupError as exc:
        print(f"onigiri backup: {exc}", file=sys.stderr)
        return 1
    except OSError:
        print("onigiri backup: Could not access the executable, store or backup storage.", file=sys.stderr)
        return 1
    print(f"Verified backup saved as {target.name}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
