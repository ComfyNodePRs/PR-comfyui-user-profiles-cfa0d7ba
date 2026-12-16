"""Encrypts an open profile after ComfyUI dies.

A crash, a killed process or a closed console window ends ComfyUI without running its exit
handlers. This small process waits for that and encrypts what was left open. It needs no
password: encrypting only takes the public key stored with the profile.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import select
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

if __name__ == "__main__":
    # ComfyUI loads this folder under another name, but this is a program of its own.
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from profiles import instance_lock  # noqa: E402
from profiles.service import ProfileService  # noqa: E402
from profiles.store import Store  # noqa: E402

log = logging.getLogger(__name__)

LOCK_TIMEOUT = 60
PARENT_CHECK_SECONDS = 2
RETRY_SECONDS = 10
RETRIES = 30


class HandOver(Exception):
    """A new ComfyUI wants the profiles and will finish the work itself."""


def encrypt_leftovers(directory: Path, base: Path, defaults: list[Path]) -> None:
    lock_path = directory / ".lock"
    instance_lock.acquire(lock_path, LOCK_TIMEOUT)

    def stop_if_wanted() -> None:
        if instance_lock.is_wanted(lock_path):
            raise HandOver

    async def run() -> None:
        shutil.rmtree(directory / "previews", ignore_errors=True)
        host = SimpleNamespace(base=base, input=defaults[0], output=defaults[1])
        service = ProfileService(host, Store(directory))
        service.interrupt = stop_if_wanted
        for _ in range(RETRIES):
            stop_if_wanted()
            await service.recover()
            if not service.leftovers():
                return
            # Another program still has a file open.
            for _ in range(RETRY_SECONDS):
                stop_if_wanted()
                await asyncio.sleep(1)
        log.warning("Some files stay open in another program, so the next start encrypts them")

    asyncio.run(run())


def wait_for_exit(parent: int) -> None:
    """Return when ComfyUI ends. It holds the other end of the pipe, so that closes with it."""
    if os.name == "nt":
        sys.stdin.buffer.read()
        return
    # Processes that ComfyUI forked may survive it and keep the pipe open.
    while os.getppid() == parent:
        readable, _, _ = select.select([sys.stdin], [], [], PARENT_CHECK_SECONDS)
        if readable and not os.read(sys.stdin.fileno(), 1024):
            return


def main() -> None:
    config = json.loads(sys.stdin.buffer.readline())
    directory = Path(config["directory"])
    wait_for_exit(config["parent"])
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        encrypt_leftovers(
            directory, Path(config["base"]), [Path(folder) for folder in config["defaults"]]
        )
        log.info("Done")
    except HandOver:
        log.info("ComfyUI started again and takes over")
    except Exception:
        log.exception("Could not finish")


if __name__ == "__main__":
    main()
