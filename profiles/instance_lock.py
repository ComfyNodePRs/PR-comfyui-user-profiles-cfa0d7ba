"""Prevents two ComfyUI processes from managing the same profiles at once."""

from __future__ import annotations

import os
import time
from pathlib import Path

if os.name == "nt":
    import msvcrt

    def _try_lock(descriptor: int) -> None:
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def _try_lock(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


# A request left behind by a crash must not stop later watchdogs.
REQUEST_LIFETIME = 120


def _wanted_path(path: Path) -> Path:
    return path.with_name(path.name + "-wanted")


def is_wanted(path: Path) -> bool:
    """True when ComfyUI waits for a lock that the watchdog holds."""
    try:
        age = time.time() - _wanted_path(path).stat().st_mtime
    except OSError:
        return False
    return age < REQUEST_LIFETIME


def request(path: Path, timeout: float) -> int:
    """Acquire the lock, asking a watchdog that is still encrypting to stop."""
    wanted = _wanted_path(path)
    wanted.touch()
    try:
        return acquire(path, timeout)
    finally:
        wanted.unlink(missing_ok=True)


def acquire(path: Path, timeout: float) -> int:
    """Return an open descriptor that holds the lock until the process ends.

    The timeout covers restarts, where the old process may still be closing.
    """
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + timeout
    while True:
        try:
            _try_lock(descriptor)
            return descriptor
        except OSError:
            if time.monotonic() >= deadline:
                os.close(descriptor)
                raise RuntimeError("Another ComfyUI instance is using these profiles") from None
            time.sleep(0.2)
