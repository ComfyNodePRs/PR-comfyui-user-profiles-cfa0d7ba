import asyncio
import base64
import hashlib
import json
import os
import time
from pathlib import Path

import pytest

from profiles import legacy, vault
from profiles.access import AttemptLimiter
from profiles.errors import ProfileError

PASSWORD = "correct horse"


def run(coroutine):
    return asyncio.run(coroutine)


async def open_profile(service, profile, password=PASSWORD, **options):
    credentials = await service.authenticate(profile, password, "127.0.0.1")
    return await service.unlock(profile, credentials, **options)


def create(service, name="Private", **data):
    return run(service.create({"name": name, "password": PASSWORD, "encrypt": True, **data}))


def add_file(profile, name="a.png", data=b"secret"):
    path = Path(profile.output_folder) / name
    path.write_bytes(data)
    return path


def error_code(coroutine) -> str:
    with pytest.raises(ProfileError) as caught:
        run(coroutine)
    return caught.value.code


def test_unlock_and_lock_cycle(service, host):
    profile = create(service)
    run(open_profile(service, profile))
    assert host.current == (profile.input_folder, profile.output_folder)
    assert service.guarded and profile.dirty
    picture = add_file(profile)

    result = run(service.lock())
    assert result.processed == 1
    assert not picture.exists()
    assert host.current is None and service.active is None and not profile.dirty
    assert set(host.forgotten_assets) == set(profile.folders) and host.indexing

    run(open_profile(service, profile))
    assert picture.read_bytes() == b"secret"


def test_switching_locks_the_previous_profile(service):
    first, second = create(service, "First"), create(service, "Second")
    run(open_profile(service, first))
    picture = add_file(first)
    run(open_profile(service, second))
    assert service.active is second
    assert not picture.exists()


def test_password_change_keeps_locked_files_readable(service, make_service):
    profile = create(service)
    run(open_profile(service, profile))
    picture = add_file(profile)
    run(service.lock())
    run(service.update(profile.id, {"password": PASSWORD, "new_password": "another one"}, "x"))

    service = make_service()
    profile = service.store.get(profile.id)
    assert error_code(open_profile(service, profile)) == "wrong_password"
    run(open_profile(service, profile, "another one"))
    assert picture.read_bytes() == b"secret"


def test_crash_recovery_needs_no_password(service, make_service):
    profile = create(service)
    run(open_profile(service, profile))
    picture = add_file(profile)

    service = make_service()
    run(service.recover())
    assert not picture.exists()
    assert not service.store.get(profile.id).dirty


def test_recovery_respects_the_setting(service, make_service):
    profile = create(service, lock_on_exit=False)
    run(open_profile(service, profile))
    picture = add_file(profile)
    service.shutdown()
    run(make_service().recover())
    assert picture.exists()


def test_shutdown_encrypts(service):
    profile = create(service)
    run(open_profile(service, profile))
    picture = add_file(profile)
    service.shutdown()
    assert not picture.exists()


def test_missing_folder_stays_dirty(service):
    profile = create(service)
    run(open_profile(service, profile))
    Path(profile.output_folder).rename(Path(profile.output_folder + "-unplugged"))
    result = run(service.lock())
    assert result.failures and profile.dirty


def test_busy_queue_needs_confirmation(service, host):
    profile = create(service)
    run(open_profile(service, profile))
    host.busy = True
    assert error_code(service.lock()) == "queue_busy"
    assert service.active is profile
    run(service.lock(force=True))
    assert host.stopped and service.active is None


def test_auto_lock(service, host):
    profile = create(service, auto_lock_minutes=1)
    run(open_profile(service, profile))
    run(service.auto_lock())
    assert service.active is profile

    service.last_activity = time.monotonic() - 61
    host.busy = True
    run(service.auto_lock())
    assert service.active is profile

    host.busy = False
    service.last_activity = time.monotonic() - 61
    run(service.auto_lock())
    assert service.active is None
    assert host.events[-1]["reason"] == "idle"


def test_failed_unlock_locks_again(service, host, monkeypatch):
    profile = create(service)
    run(open_profile(service, profile))
    picture = add_file(profile)
    run(service.lock())

    def broken(*_):
        raise OSError("disk full")

    monkeypatch.setattr(host, "use_folders", broken)
    with pytest.raises(OSError):
        run(open_profile(service, profile))
    assert service.active is None and not picture.exists()


def test_delete_returns_the_files(service):
    profile = create(service)
    run(open_profile(service, profile))
    picture = add_file(profile)
    run(service.lock())

    async def delete(**options):
        credentials = await service.authenticate(profile, PASSWORD, "x")
        return await service.delete(profile, credentials, **options)

    damaged = picture.with_name("b.png.encrypted")
    damaged.write_bytes(picture.with_name("a.png.encrypted").read_bytes()[:-1])
    assert error_code(delete()) == "decrypt_failed"
    assert not picture.exists() and profile.id in service.store.profiles

    run(delete(force=True))
    assert picture.read_bytes() == b"secret"
    assert not service.store.profiles


def test_disabling_encryption_requires_an_open_profile(service):
    profile = create(service)
    change = {"password": PASSWORD, "encrypt": False}
    assert error_code(service.update(profile.id, change, "x")) == "needs_unlock"
    run(open_profile(service, profile))
    picture = add_file(profile)
    run(service.update(profile.id, change, "x"))
    run(service.lock())
    assert picture.exists()


@pytest.mark.parametrize(
    "data",
    [
        {"password": ""},
        {"password": "short"},
        {"name": " "},
        {"name": "x" * 65},
        {"name": "a\nb"},
        {"auto_lock_minutes": -1},
        {"auto_lock_minutes": "5"},
        {"input_folder": "relative/path"},
        {"input_folder": 5},
    ],
)
def test_invalid_profiles_are_rejected(service, data):
    with pytest.raises(ProfileError):
        create(service, **data)
    assert not service.store.profiles


def test_folder_policy(service, host, tmp_path):
    outside = tmp_path / "Documents"
    outside.mkdir()
    escapes = [outside, host.input / ".." / "user", host.base, Path(outside.anchor)]
    for folder in escapes:
        with pytest.raises(ProfileError):
            create(service, input_folder=str(folder))
    for shared in (host.input, host.output):
        with pytest.raises(ProfileError):
            create(service, input_folder=str(shared))
    with pytest.raises(ProfileError):
        service.policy.browse(str(outside))

    with pytest.raises(ProfileError, match="own folders"):
        create(service, input_folder=str(host.input / "mine"))
    folder = service.vaults / "mine"
    create(service, input_folder=str(folder), encrypt=False)
    open_profile_data = {"name": "Other", "input_folder": str(folder / "nested")}
    with pytest.raises(ProfileError, match="already used"):
        run(service.create(open_profile_data))
    shared = run(service.create({"name": "Shared", "input_folder": str(host.input / "mine")}))
    assert Path(shared.input_folder).is_dir()


@pytest.mark.skipif(os.name != "nt", reason="UNC paths are a Windows concept")
def test_network_paths_are_refused_without_access(service, monkeypatch):
    monkeypatch.setattr(os.path, "realpath", lambda path: pytest.fail("touched the network"))
    with pytest.raises(ProfileError):
        service.policy.resolve(r"\\attacker\share", private=False)


def test_rate_limit():
    now = [0.0]
    limiter = AttemptLimiter(clock=lambda: now[0])
    for _ in range(5):
        limiter.check("ip", "id")
        limiter.fail("ip", "id")
    with pytest.raises(ProfileError) as caught:
        limiter.check("ip", "id")
    assert caught.value.status == 429
    limiter.check("other", "id")
    now[0] = 31
    limiter.check("ip", "id")


def test_unreadable_profiles_are_never_replaced(service, make_service):
    create(service)
    good = service.store.path.read_text()
    service.store.path.write_text("{broken")
    assert len(make_service().store.profiles) == 1

    service.store.backup_path.write_text("{broken")
    with pytest.raises(RuntimeError):
        make_service()
    assert service.store.path.read_text() == "{broken"
    assert good


def write_v1(host, folder: Path, password: str) -> Path:
    salt, encryption_salt = "aabb", base64.b64encode(b"0123456789abcdef").decode()
    directory = host.user / "user_profiles"
    directory.mkdir(exist_ok=True)
    data = {
        "profiles": {
            "Open": {"password_hash": "", "salt": "", "input_folder": "", "output_folder": ""},
            "Old": {
                "password_hash": hashlib.sha256((password + salt).encode()).hexdigest(),
                "salt": salt,
                "input_folder": "",
                "output_folder": str(folder),
                "encrypt_folders": True,
                "encryption_salt": encryption_salt,
            },
        }
    }
    (directory / "profiles.json").write_text(json.dumps(data))
    token = legacy.file_cipher(password, encryption_salt).encrypt(b"old secret")
    picture = folder / "old.png"
    picture.with_name("old.png.encrypted").write_bytes(token)
    return picture


def by_name(service, name):
    return next(p for p in service.store.profiles.values() if p.name == name)


def test_migration_from_v1(host, make_service, tmp_path):
    folder = tmp_path / "external"
    folder.mkdir()
    picture = write_v1(host, folder, "old")
    service = make_service()
    profile = by_name(service, "Old")
    assert not by_name(service, "Open").protected
    assert error_code(open_profile(service, profile, "wrong")) == "wrong_password"

    run(service.recover())
    assert run(open_profile(service, profile, "old")).failures == []
    assert picture.read_bytes() == b"old secret"
    run(service.lock())
    encrypted = picture.with_name("old.png.encrypted")
    assert encrypted.read_bytes().startswith(b"CUPFILE2")

    service = make_service()
    profile = by_name(service, "Old")
    assert not profile.legacy and not profile.legacy_salt
    run(open_profile(service, profile, "old"))
    assert picture.read_bytes() == b"old secret"
    for path in service.store.directory.glob("*.json*"):
        assert "password_hash" not in path.read_text()


def test_rescue_files_left_by_an_old_password_change(host, make_service, tmp_path):
    folder = tmp_path / "external"
    folder.mkdir()
    picture = write_v1(host, folder, "first password")
    config = host.user / "user_profiles" / "profiles.json"
    data = json.loads(config.read_text())
    data["profiles"]["Old"]["password_hash"] = hashlib.sha256(b"secondaabb").hexdigest()
    config.write_text(json.dumps(data))

    service = make_service()
    result = run(open_profile(service, by_name(service, "Old"), "second"))
    assert len(result.failures) == 1 and not picture.exists()
    assert len(run(service.rescue("nope")).failures) == 1
    assert run(service.rescue("first password")).failures == []
    assert picture.read_bytes() == b"old secret"
    run(service.lock())
    assert not vault.unlock([folder], None).processed


def test_migration_refuses_a_shared_folder_and_delete_returns_its_files(host, make_service):
    picture = write_v1(host, host.output, "old")
    service = make_service()
    profile = by_name(service, "Old")
    assert error_code(open_profile(service, profile, "old")) == "folder_unsafe"
    assert not picture.exists() and profile.legacy

    async def delete():
        credentials = await service.authenticate(profile, "old", "x")
        return await service.delete(profile, credentials)

    run(delete())
    assert picture.read_bytes() == b"old secret"


def test_failed_legacy_delete_encrypts_again(host, make_service, tmp_path):
    folder = tmp_path / "external"
    folder.mkdir()
    picture = write_v1(host, folder, "old")
    (folder / "bad.png.encrypted").write_bytes(b"gAAAAA-not-a-token")
    service = make_service()
    profile = by_name(service, "Old")

    async def delete():
        credentials = await service.authenticate(profile, "old", "x")
        return await service.delete(profile, credentials)

    assert error_code(delete()) == "decrypt_failed"
    assert not picture.exists() and picture.with_name("old.png.encrypted").exists()
    run(open_profile(make_service(), profile, "old"))
    assert picture.read_bytes() == b"old secret"


def test_password_stays_while_files_are_encrypted(service):
    profile = create(service)
    run(open_profile(service, profile))
    damaged = Path(profile.output_folder) / "a.png.encrypted"
    damaged.write_bytes(b"CUPFILE2 damaged")
    change = {"password": PASSWORD, "new_password": "", "encrypt": False}
    assert error_code(service.update(profile.id, change, "x")) == "files_encrypted"
    assert profile.protected and profile.encrypt
    damaged.unlink()
    run(service.update(profile.id, change, "x"))
    assert not profile.protected


@pytest.mark.parametrize("edit", ["create", "update"])
def test_existing_files_are_encrypted_when_encryption_is_enabled(service, edit):
    folder = service.vaults / "existing"
    folder.mkdir()
    picture = folder / "a.png"
    picture.write_bytes(b"secret")
    profile = create(service, output_folder=str(folder), encrypt=edit == "create")
    if edit == "update":
        assert picture.exists()
        run(service.update(profile.id, {"password": PASSWORD, "encrypt": True}, "x"))
    assert not picture.exists() and not profile.dirty
    run(open_profile(service, profile))
    assert picture.read_bytes() == b"secret"


def test_changing_a_folder_never_leaves_files_behind(service):
    profile = create(service)
    run(open_profile(service, profile))
    picture = add_file(profile)
    change = {"password": PASSWORD, "output_folder": str(service.vaults / "new")}
    assert error_code(service.update(profile.id, change, "x")) == "folder_not_empty"
    picture.unlink()
    run(service.update(profile.id, change, "x"))
    assert profile.output_folder == change["output_folder"]


def test_unsaved_keys_are_never_used(service, make_service, monkeypatch):
    profile = run(service.create({"name": "Plain", "output_folder": str(service.vaults / "x")}))
    run(open_profile(service, profile))
    picture = add_file(profile)

    def broken(*_):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", broken)
        change = {"new_password": PASSWORD, "encrypt": True}
        assert error_code(service.update(profile.id, change, "x")) == "save_failed"
        with pytest.raises(ProfileError):
            create(service, "Other")
    assert not profile.protected and len(service.store.profiles) == 1
    service.shutdown()
    assert picture.exists()
    assert not next(iter(make_service().store.profiles.values())).protected


@pytest.mark.skipif(os.name != "nt", reason="Junctions are a Windows concept")
def test_junctions_are_not_followed(service, tmp_path):
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"keep")
    profile = create(service)
    run(open_profile(service, profile))
    _winapi.CreateJunction(str(outside), str(Path(profile.output_folder) / "link"))
    run(service.lock())
    assert (outside / "keep.txt").exists()


def test_asset_index_cleanup_is_retried(service, host):
    profile = create(service)
    run(open_profile(service, profile))
    host.index_locked = True
    run(service.lock())
    assert not host.forgotten_assets
    host.index_locked = False
    run(service._retry_forget_assets())
    assert set(host.forgotten_assets) == set(profile.folders)


def test_shared_folders_keep_their_asset_index(service, host):
    run(service._forget_assets([host.output]))
    assert not host.forgotten_assets
