"""Starts the process that encrypts an open profile if ComfyUI dies."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

PROGRAM = Path(__file__).resolve().with_name("watchdog_process.py")


class Watchdog:
    """Runs one watchdog process for as long as ComfyUI runs."""

    def __init__(self, directory: Path, base: Path, defaults: list[Path]):
        self._config = {
            "parent": os.getpid(),
            "directory": str(directory),
            "base": str(base),
            "defaults": [str(folder) for folder in defaults],
        }
        self._log_path = directory / "watchdog.log"
        self._process: subprocess.Popen | None = None

    def ensure_running(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        # A console of its own: closing ComfyUI's window must not close this process too.
        options = (
            {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        try:
            with self._log_path.open("w", encoding="utf-8") as output:
                self._process = subprocess.Popen(
                    [sys.executable, str(PROGRAM)],
                    stdin=subprocess.PIPE,
                    stdout=output,
                    stderr=output,
                    cwd=self._log_path.parent,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                    **options,
                )
            self._process.stdin.write(json.dumps(self._config).encode("utf-8") + b"\n")
            self._process.stdin.flush()
        except OSError as error:
            log.warning(
                "[User Profiles] The watchdog did not start, so files left open by a crash are "
                "only encrypted on the next start: %s",
                error,
            )
