import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_service import add_file, create, open_profile, run

from profiles import crypto, instance_lock, vault
from profiles.watchdog import Watchdog
from profiles.watchdog_process import HandOver, encrypt_leftovers

PARENT = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from profiles import instance_lock
from profiles.watchdog import Watchdog
directory, base = Path(sys.argv[2]), Path(sys.argv[3])
instance_lock.request(directory / ".lock", 5)
Watchdog(directory, base, [base / "input", base / "output"]).ensure_running()
print("ready", flush=True)
time.sleep(60)
"""


def wait_until(condition, timeout=20):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)


@pytest.fixture
def opened(service):
    profile = create(service)
    run(open_profile(service, profile))
    return profile, add_file(profile)


def test_killed_process_leaves_encrypted_files(service, host, opened):
    _, picture = opened
    root = Path(__file__).resolve().parent.parent
    directory = service.store.directory
    previews = directory / "previews"
    previews.mkdir()
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT, str(root), str(directory), str(host.base)],
        stdout=subprocess.PIPE,
    )
    assert parent.stdout.readline().strip() == b"ready"
    time.sleep(1)
    assert picture.exists()
    parent.kill()
    parent.wait()
    log = directory / "watchdog.log"
    wait_until(lambda: log.exists() and "Done" in log.read_text())
    assert not picture.exists() and picture.with_name("a.png.encrypted").exists()
    assert not previews.exists()


def test_new_comfyui_takes_over(service, host, opened, monkeypatch):
    _, picture = opened
    lock = service.store.directory / ".lock"
    descriptors = []
    real = instance_lock.acquire
    monkeypatch.setattr(
        instance_lock, "acquire", lambda *args: descriptors.append(real(*args)) or descriptors[-1]
    )
    lock.with_name(".lock-wanted").touch()
    with pytest.raises(HandOver):
        encrypt_leftovers(service.store.directory, host.base, [host.input, host.output])
    assert picture.exists()
    os.utime(lock.with_name(".lock-wanted"), (0, 0))
    assert not instance_lock.is_wanted(lock)
    for descriptor in descriptors:
        os.close(descriptor)


def test_unlock_starts_the_watchdog_only_when_needed(service):
    class Recorder:
        started = 0

        def ensure_running(self):
            self.started += 1

    service.watchdog = Recorder()
    run(open_profile(service, create(service, "Plain", encrypt=False)))
    run(open_profile(service, create(service, "Manual", lock_on_exit=False)))
    assert service.watchdog.started == 0
    run(open_profile(service, create(service, "Encrypted")))
    assert service.watchdog.started == 1


def test_a_missing_interpreter_is_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", str(tmp_path / "nope"))
    Watchdog(tmp_path, tmp_path, [tmp_path, tmp_path]).ensure_running()


def test_handover_stops_in_the_middle_of_a_file(tmp_path):
    picture = tmp_path / "video.mp4"
    picture.write_bytes(os.urandom(5 * 1024 * 1024))
    original = picture.read_bytes()
    chunks = []

    def stop():
        chunks.append(1)
        if len(chunks) == 3:
            raise HandOver

    key = crypto.public_key_of(crypto.generate_private_key())
    with pytest.raises(HandOver):
        vault.lock([tmp_path], key, interrupt=stop)
    assert [path.name for path in tmp_path.iterdir()] == ["video.mp4"]
    assert picture.read_bytes() == original
