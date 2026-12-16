import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

from profiles import crypto  # noqa: E402
from profiles.service import ProfileService  # noqa: E402
from profiles.store import Store  # noqa: E402


class FakeHost:
    """Stands in for ComfyUI, so the tests need neither torch nor a running server."""

    def __init__(self, base: Path):
        self.base = base / "ComfyUI"
        self.user = self.base / "user"
        self.input = self.base / "input"
        self.output = self.base / "output"
        for folder in (self.user, self.input, self.output):
            folder.mkdir(parents=True)
        self.current = None
        self.busy = False
        self.stopped = False
        self.forgotten = 0
        self.indexing = True
        self.forgotten_assets = []
        self.index_locked = False
        self.events = []

    def use_folders(self, profile_id, input_folder, output_folder):
        self.current = (input_folder or str(self.input), output_folder or str(self.output))

    def restore_folders(self):
        self.current = None

    def clear_previews(self):
        pass

    def queue_busy(self):
        return self.busy

    async def stop_queue(self):
        self.busy = False
        self.stopped = True
        return True

    async def forget_runs(self):
        self.forgotten += 1

    async def pause_indexing(self):
        self.indexing = False

    def resume_indexing(self):
        self.indexing = True

    async def forget_assets(self, folders):
        if self.index_locked:
            return False
        self.forgotten_assets += folders
        return True

    async def notify(self, data):
        self.events.append(data)


@pytest.fixture(autouse=True)
def fast_scrypt(monkeypatch):
    monkeypatch.setattr(crypto, "SCRYPT_N", 2**10)


@pytest.fixture
def host(tmp_path):
    return FakeHost(tmp_path)


@pytest.fixture
def make_service(host):
    """Each call loads the state from disk again, like a ComfyUI restart."""
    return lambda: ProfileService(host, Store(host.user / "user_profiles"))


@pytest.fixture
def service(make_service):
    return make_service()
