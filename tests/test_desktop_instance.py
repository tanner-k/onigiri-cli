"""One desktop instance per data directory; a second launch focuses the first.

Uses a short temporary directory rather than ``tmp_path``: a Unix socket
path is limited to ~104 bytes on macOS, and pytest's paths can exceed it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from onigiri.desktop.instance import SingleInstance


@pytest.fixture()
def home() -> Iterator[Path]:
    directory = Path(tempfile.mkdtemp(prefix="oni-"))
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


@pytest.fixture()
def first(home: Path) -> Iterator[SingleInstance]:
    instance = SingleInstance(home)
    assert instance.acquire()
    try:
        yield instance
    finally:
        instance.release()


def test_a_second_instance_cannot_acquire(first: SingleInstance, home: Path) -> None:
    assert not SingleInstance(home).acquire()


def test_a_second_launch_focuses_the_first(first: SingleInstance, home: Path) -> None:
    focused = threading.Event()
    assert first.listen(focused.set)
    assert SingleInstance(home).notify()
    assert focused.wait(5)


def test_notify_reports_when_nobody_is_listening(home: Path) -> None:
    assert not SingleInstance(home).notify()


def test_a_stale_socket_from_a_crash_does_not_block_listening(home: Path) -> None:
    (home / "desktop.sock").write_text("")
    instance = SingleInstance(home)
    assert instance.acquire()
    try:
        focused = threading.Event()
        assert instance.listen(focused.set)
        assert SingleInstance(home).notify()
        assert focused.wait(5)
    finally:
        instance.release()


def test_release_lets_the_next_launch_in(first: SingleInstance, home: Path) -> None:
    first.release()
    nxt = SingleInstance(home)
    assert nxt.acquire()
    nxt.release()


def test_a_crashed_holder_releases_the_lock(home: Path) -> None:
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys; from pathlib import Path\n"
         "from onigiri.desktop.instance import SingleInstance\n"
         "held = SingleInstance(Path(sys.argv[1]))\n"
         "assert held.acquire()\n"
         "print('locked', flush=True); sys.stdin.read()",
         str(home)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "locked"
        assert not SingleInstance(home).acquire()
    finally:
        holder.kill()
        holder.wait(5)
    survivor = SingleInstance(home)
    assert survivor.acquire()
    survivor.release()


def test_listen_degrades_when_the_socket_path_is_too_long(tmp_path: Path) -> None:
    deep = tmp_path / ("x" * 120)
    deep.mkdir()
    instance = SingleInstance(deep)
    assert instance.acquire()
    try:
        # Focus forwarding is lost; the instance lock itself still holds.
        assert not instance.listen(lambda: None)
        assert not SingleInstance(deep).acquire()
    finally:
        instance.release()
