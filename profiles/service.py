"""Profile lifecycle: create, unlock, switch, lock and recover."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import crypto, legacy, vault
from .access import AttemptLimiter, OpenRequests, Sessions
from .errors import ProfileError
from .folders import FolderPolicy, contains, overlaps
from .store import Profile, Store

log = logging.getLogger(__name__)

MAX_NAME_LENGTH = 64
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 1024
MAX_AUTO_LOCK_MINUTES = 24 * 60
TICK_SECONDS = 15

Emit = Callable[[dict], None]


@dataclass
class Credentials:
    private_key: bytes | None = None
    password: str = ""


def _ignore(_: dict) -> None:
    pass


def _reporter(stage: str, emit: Emit) -> vault.Progress:
    def report(current: int, total: int, name: str) -> None:
        emit({"type": "progress", "stage": stage, "current": current, "total": total, "file": name})

    return report


class ProfileService:
    def __init__(self, host, store: Store, watchdog=None):
        self.host = host
        self.watchdog = watchdog
        # Set by the watchdog: raises when encrypting must stop.
        self.interrupt: vault.Interrupt | None = None
        self.store = store
        self.vaults = store.directory / "vaults"
        self.vaults.mkdir(parents=True, exist_ok=True)
        self.policy = FolderPolicy(
            host.base, [host.input, host.output], self.vaults, store.allowed_roots
        )
        self.sessions = Sessions()
        self.requests = OpenRequests(self.sessions)
        self.limiter = AttemptLimiter()
        self.active: Profile | None = None
        self.ready = False
        self.skip_token = secrets.token_urlsafe(16)
        self.last_activity = time.monotonic()
        self._operation = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        # Folders whose names may still be in ComfyUI's asset index.
        self._indexed: set[Path] = set()

    @property
    def busy(self) -> bool:
        return self._operation.locked()

    @property
    def guarded(self) -> bool:
        """True while a password-protected profile is open, opening or closing."""
        return self.active is not None and self.active.protected

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def require_idle(self) -> None:
        if self.busy:
            raise ProfileError("Another profile operation is still running", 409, "busy")

    async def _require_empty_queue(self, force: bool = False) -> None:
        if not self.host.queue_busy():
            return
        if not force:
            raise ProfileError("ComfyUI is still generating", 409, "queue_busy")
        if not await self.host.stop_queue():
            raise ProfileError("The running job did not stop in time", 409, "queue_stuck")

    def run_detached(self, coroutine) -> asyncio.Task:
        """Run an operation that must finish even if the browser disconnects."""
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # Passwords

    async def authenticate(self, profile: Profile, password: object, remote: str) -> Credentials:
        if not profile.protected:
            return Credentials()
        self.limiter.check(remote, profile.id)
        if not isinstance(password, str) or not 0 < len(password) <= MAX_PASSWORD_LENGTH:
            raise ProfileError("Incorrect password", 401, "wrong_password")
        # Count the attempt first so parallel requests cannot slip past the limit.
        self.limiter.fail(remote, profile.id)
        try:
            credentials = await asyncio.to_thread(self._verify, profile, password)
        except crypto.WrongPassword:
            raise ProfileError("Incorrect password", 401, "wrong_password") from None
        self.limiter.succeed(remote, profile.id)
        return credentials

    @staticmethod
    def _verify(profile: Profile, password: str) -> Credentials:
        if profile.legacy:
            if not legacy.verify_password(
                password, profile.legacy["password_hash"], profile.legacy["salt"]
            ):
                raise crypto.WrongPassword()
            return Credentials(password=password)
        key = crypto.unwrap_private_key(
            profile.wrapped_key, crypto.b64decode(profile.public_key), password
        )
        return Credentials(key, password)

    @staticmethod
    def _new_keys(private_key: bytes, password: str) -> dict:
        return {
            "public_key": crypto.b64encode(crypto.public_key_of(private_key)),
            "wrapped_key": crypto.wrap_private_key(private_key, password),
        }

    # Validation

    @staticmethod
    def _check_new_password(password: object) -> None:
        if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
            raise ProfileError(f"Use a password with at least {MIN_PASSWORD_LENGTH} characters")
        if len(password) > MAX_PASSWORD_LENGTH:
            raise ProfileError("The password is too long")

    def _check_name(self, name: object, current_id: str = "") -> str:
        name = name.strip() if isinstance(name, str) else ""
        if not name or len(name) > MAX_NAME_LENGTH or not name.isprintable():
            raise ProfileError(f"Use a name with 1 to {MAX_NAME_LENGTH} characters")
        for other in self.store.profiles.values():
            if other.id != current_id and other.name.casefold() == name.casefold():
                raise ProfileError("A profile with this name already exists", 409, "name_taken")
        return name

    @staticmethod
    def _check_minutes(value: object) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ProfileError("Auto-lock must be a whole number of minutes")
        if not 0 <= value <= MAX_AUTO_LOCK_MINUTES:
            raise ProfileError(f"Auto-lock must be between 0 and {MAX_AUTO_LOCK_MINUTES} minutes")
        return value

    def _check_folder(self, profile_id: str, kind: str, value: object, private: bool) -> str:
        if not isinstance(value, str):
            raise ProfileError("Invalid folder")
        if private and not value.strip():
            value = str(self.vaults / profile_id / kind)
        folder = self.policy.resolve(value, private=private)
        for other in self.store.profiles.values():
            if folder and other.id != profile_id and (private or other.protected):
                if any(overlaps(folder, used) for used in other.folders):
                    raise ProfileError(f"This folder is already used by '{other.name}'")
        return folder

    # Management

    async def create(self, data: dict) -> Profile:
        self.require_idle()
        async with self._operation:
            profile = Profile(name=self._check_name(data.get("name")))
            password = data.get("password") or ""
            profile.encrypt = data.get("encrypt") is True
            if profile.encrypt and not password:
                raise ProfileError("Encryption requires a password")
            if password:
                self._check_new_password(password)
            profile.auto_lock_minutes = self._check_minutes(data.get("auto_lock_minutes", 0))
            profile.lock_on_exit = data.get("lock_on_exit", True) is True
            for kind in ("input", "output"):
                attribute = f"{kind}_folder"
                value = data.get(attribute, "")
                setattr(
                    profile, attribute, self._check_folder(profile.id, kind, value, bool(password))
                )
            if password:
                keys = await asyncio.to_thread(
                    self._new_keys, crypto.generate_private_key(), password
                )
                profile.public_key, profile.wrapped_key = keys["public_key"], keys["wrapped_key"]
            profile.dirty = profile.encrypt
            self.store.add(profile)
            if profile.encrypt:
                await self._encrypt(profile, _ignore)
            return profile

    async def _check_folder_change(self, profile: Profile, folders: tuple[str, str]) -> None:
        """A folder the profile stops using must not keep decrypted or unreadable files."""
        dropped = [
            old for old in profile.folders if not any(contains(new, old) for new in folders if new)
        ]
        occupied = vault.has_files if profile.encrypt else vault.has_encrypted_files
        for folder in dropped:
            if await asyncio.to_thread(occupied, [folder]):
                raise ProfileError(
                    f"Move the files out of '{folder}' before choosing another folder",
                    409,
                    "folder_not_empty",
                )

    async def update(
        self, profile_id: str, data: dict, remote: str, token: str | None = None
    ) -> Profile:
        self.require_idle()
        async with self._operation:
            profile = self.store.get(profile_id)
            credentials = await self.authenticate(profile, data.get("password"), remote)
            if profile.legacy:
                raise ProfileError("Unlock this profile once before editing it", 409, "needs_unlock")
            is_active = self.active is profile

            name = self._check_name(data.get("name", profile.name), profile.id)
            minutes = self._check_minutes(data.get("auto_lock_minutes", profile.auto_lock_minutes))
            encrypt = data.get("encrypt", profile.encrypt) is True
            new_password = data.get("new_password")
            if new_password:
                self._check_new_password(new_password)
            protected = profile.protected if new_password is None else bool(new_password)
            if encrypt and not protected:
                raise ProfileError("Encryption requires a password")
            if profile.protected and not protected:
                if await asyncio.to_thread(vault.has_encrypted_files, profile.folders):
                    raise ProfileError(
                        "Some files are still encrypted. Removing the password would make them "
                        "unreadable forever",
                        409,
                        "files_encrypted",
                    )

            current = (profile.input_folder, profile.output_folder)
            folders = (
                data.get("input_folder", profile.input_folder),
                data.get("output_folder", profile.output_folder),
            )
            storage_changed = (folders, encrypt, protected) != (
                current, profile.encrypt, profile.protected
            )
            if storage_changed:
                if (profile.encrypt or profile.dirty) and not is_active:
                    raise ProfileError(
                        "Unlock this profile before changing its folders or encryption",
                        409,
                        "needs_unlock",
                    )
                if is_active:
                    await self._require_empty_queue()
                folders = (
                    self._check_folder(profile.id, "input", folders[0], protected),
                    self._check_folder(profile.id, "output", folders[1], protected),
                )
                await self._check_folder_change(profile, folders)

            changes = {
                "name": name,
                "auto_lock_minutes": minutes,
                "lock_on_exit": data.get("lock_on_exit", profile.lock_on_exit) is True,
            }
            if new_password:
                key = credentials.private_key or crypto.generate_private_key()
                changes |= await asyncio.to_thread(self._new_keys, key, new_password)
            elif not protected:
                changes |= {"public_key": "", "wrapped_key": {}}
            if storage_changed:
                changes |= {
                    "input_folder": folders[0],
                    "output_folder": folders[1],
                    "encrypt": encrypt,
                    "dirty": encrypt,
                }
            old_folders = profile.folders
            self.store.commit(profile, **changes)

            if is_active:
                self._guard_against_crashes(profile)
                if new_password:
                    if token and not self.sessions.valid(token):
                        self.sessions.add(token)
                    self.sessions.keep_only(token)
                    self.requests.abort_unauthorized()
                if storage_changed:
                    await self.host.pause_indexing()
                    self.host.use_folders(profile.id, *folders)
                    await self.host.forget_runs()
                    if profile.protected:
                        await self._forget_assets(old_folders)
                    self.host.resume_indexing()
            elif storage_changed and encrypt:
                await self._encrypt(profile, _ignore)
            return profile

    async def delete(
        self, profile: Profile, credentials: Credentials, *, force: bool = False,
        emit: Emit = _ignore,
    ) -> vault.Result:
        """Decrypt the files, then forget the profile and its key."""
        async with self._operation:
            self.store.get(profile.id)
            if self.active is profile:
                raise ProfileError("Lock this profile before deleting it", 409, "profile_active")
            result = vault.Result()
            if credentials.password:
                await self._adopt_legacy(profile, credentials)
                self.store.commit(profile, dirty=profile.encrypt)
                result = await self._decrypt(profile, credentials, emit)
                if result.failures and not force:
                    exposed = 0
                    if profile.encrypt:
                        exposed = len((await self._encrypt(profile, emit)).failures)
                    note = ", but the files already decrypted stay readable" if exposed else ""
                    raise ProfileError(
                        f"{len(result.failures)} files could not be decrypted, "
                        f"so the profile was kept{note}",
                        409,
                        "decrypt_failed",
                    )
            self.store.remove(profile.id)
            self.store.drop_v1_leftovers()
            return result

    # Unlock and lock

    async def unlock(
        self, profile: Profile, credentials: Credentials, *, force: bool = False,
        client_id: str | None = None, token: str | None = None, emit: Emit = _ignore,
    ) -> vault.Result:
        async with self._operation:
            self.store.get(profile.id)
            await self._require_empty_queue(force)
            for folder in profile.folders:
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                except OSError:
                    raise ProfileError(f"'{folder}' is not available", 409, "folder_missing") from None

            if profile.encrypt:
                for folder in profile.folders:
                    self._require_lockable(folder)

            result = vault.Result()
            if self.active is not None:
                result.merge(await self._close(emit))
            self.active = profile
            try:
                if token:
                    self.sessions.add(token)
                if profile.protected:
                    self.requests.abort_unauthorized()
                    result.merge(await self._open_vault(profile, credentials, emit))
                await self.host.pause_indexing()
                self.host.use_folders(profile.id, profile.input_folder, profile.output_folder)
                await self.host.forget_runs()
                self.host.resume_indexing()
            except BaseException:
                await self._close(emit)
                raise
            self.ready = True
            self.touch()
            await self.host.notify({"action": "unlocked", "client_id": client_id})
            return result

    def _require_lockable(self, folder: Path) -> None:
        # Version 1 accepted any folder, so it may be one that must not be encrypted again.
        try:
            self.policy.check_lockable(folder)
        except ProfileError as error:
            raise ProfileError(
                f"{error.message}. Delete this profile to get its files back, then create it "
                "again with a dedicated folder",
                409,
                "folder_unsafe",
            ) from None

    def _guard_against_crashes(self, profile: Profile) -> None:
        if self.watchdog and profile.encrypt and profile.lock_on_exit:
            self.watchdog.ensure_running()

    async def _adopt_legacy(self, profile: Profile, credentials: Credentials) -> None:
        """Replace version 1 credentials with a wrapped key pair."""
        if not profile.legacy:
            return
        key = crypto.generate_private_key()
        keys = await asyncio.to_thread(self._new_keys, key, credentials.password)
        self.store.commit(
            profile, legacy={}, legacy_salt=profile.legacy.get("encryption_salt", ""), **keys
        )
        credentials.private_key = key

    async def _open_vault(
        self, profile: Profile, credentials: Credentials, emit: Emit
    ) -> vault.Result:
        await self._adopt_legacy(profile, credentials)
        self.store.commit(profile, dirty=profile.encrypt)
        self._guard_against_crashes(profile)
        result = await self._decrypt(profile, credentials, emit)
        if profile.legacy_salt and not result.failures:
            self.store.commit(profile, legacy_salt="")
        self.store.drop_v1_leftovers()
        return result

    async def rescue(self, old_password: object, emit: Emit = _ignore) -> vault.Result:
        """Decrypt version 1 files that were left behind by an old password change."""
        if not isinstance(old_password, str) or not 0 < len(old_password) <= MAX_PASSWORD_LENGTH:
            raise ProfileError("Enter the old password")
        async with self._operation:
            profile = self.active
            if profile is None or not profile.legacy_salt:
                raise ProfileError("There are no old files to recover", 409, "nothing_to_rescue")
            result = await self._decrypt(profile, Credentials(password=old_password), emit)
            if not result.failures:
                self.store.commit(profile, legacy_salt="")
            return result

    @staticmethod
    async def _decrypt(profile: Profile, credentials: Credentials, emit: Emit) -> vault.Result:
        salt = profile.legacy_salt

        def run() -> vault.Result:
            cipher = legacy.file_cipher(credentials.password, salt) if salt else None
            return vault.unlock(
                profile.folders, credentials.private_key, cipher, _reporter("decrypt", emit)
            )

        return await asyncio.to_thread(run)

    async def _encrypt(self, profile: Profile, emit: Emit) -> vault.Result:
        return await asyncio.to_thread(self._encrypt_now, profile, emit)

    def _encrypt_now(self, profile: Profile, emit: Emit = _ignore) -> vault.Result:
        result = vault.Result()
        roots = []
        for folder in profile.folders:
            try:
                self.policy.check_lockable(folder)
                if not folder.is_dir():
                    raise ProfileError("Folder not available")
                roots.append(folder)
            except ProfileError as error:
                result.fail(folder, error)
        public_key = crypto.b64decode(profile.public_key)
        result.merge(vault.lock(roots, public_key, _reporter("encrypt", emit), self.interrupt))
        try:
            self.store.commit(profile, dirty=bool(result.failures))
        except ProfileError:
            pass  # Still marked as dirty, so the background task tries again.
        return result

    async def lock(
        self, *, force: bool = False, client_id: str | None = None, reason: str = "manual",
        emit: Emit = _ignore,
    ) -> vault.Result:
        async with self._operation:
            if self.active is None:
                return vault.Result()
            await self._require_empty_queue(force)
            result = await self._close(emit)
            await self.host.notify({"action": "locked", "client_id": client_id, "reason": reason})
            return result

    async def _close(self, emit: Emit) -> vault.Result:
        """Leave the active profile. The guard stays up until the files are encrypted."""
        profile = self.active
        self.ready = False
        result = vault.Result()
        try:
            await self.host.pause_indexing()
            self.host.restore_folders()
            await self.host.forget_runs()
            await asyncio.to_thread(self.host.clear_previews)
            if profile.encrypt and profile.public_key:
                result = await self._encrypt(profile, emit)
            if profile.protected:
                await self._forget_assets(profile.folders)
            self.host.resume_indexing()
        finally:
            self.active = None
            self.sessions.clear()
            self.skip_token = secrets.token_urlsafe(16)
        if result.failures:
            log.warning(
                "[User Profiles] %d files of '%s' are still decrypted",
                len(result.failures),
                profile.name,
            )
        return result

    async def _forget_assets(self, folders: list[Path]) -> None:
        for folder in folders:
            try:
                self.policy.check_lockable(folder)
            except ProfileError:
                continue  # A shared folder from version 1 also holds other people's files.
            self._indexed.add(folder)
        if self._indexed and await self.host.forget_assets(list(self._indexed)):
            self._indexed.clear()

    async def _retry_forget_assets(self) -> None:
        if self._indexed and self.active is None and not self.busy:
            async with self._operation:
                await self._forget_assets([])

    # Background work

    def leftovers(self) -> list[Profile]:
        return [
            profile
            for profile in self.store.profiles.values()
            if profile is not self.active and profile.dirty and profile.lock_on_exit
        ]

    async def recover(self) -> None:
        """Encrypt what a crash or a file in use left decrypted."""
        pending = self.leftovers()
        if not pending or self.busy:
            return
        async with self._operation:
            for profile in pending:
                result = await self._encrypt(profile, _ignore)
                if result.processed:
                    log.info(
                        "[User Profiles] Encrypted %d leftover files of '%s'",
                        result.processed,
                        profile.name,
                    )

    async def auto_lock(self) -> None:
        profile = self.active
        if profile is None or not self.ready or self.busy or not profile.auto_lock_minutes:
            return
        if self.host.queue_busy():
            self.touch()
        elif time.monotonic() - self.last_activity >= profile.auto_lock_minutes * 60:
            await self.lock(reason="idle")

    async def run_background(self) -> None:
        # ComfyUI may have been closed or crashed while a profile was open.
        async with self._operation:
            await self.host.pause_indexing()
            await self._forget_assets(
                [folder for p in self.store.profiles.values() if p.protected for folder in p.folders]
            )
            self.host.resume_indexing()
        while True:
            try:
                await self._retry_forget_assets()
                await self.recover()
                await self.auto_lock()
            except ProfileError:
                pass
            except Exception:
                log.exception("[User Profiles] Background task failed")
            await asyncio.sleep(TICK_SECONDS)

    def shutdown(self) -> None:
        """Last chance to encrypt before the process ends. Anything missed is recovered later."""
        profile = self.active
        if profile and profile.encrypt and profile.lock_on_exit and profile.public_key:
            log.info("[User Profiles] Encrypting '%s' before closing", profile.name)
            self._encrypt_now(profile)
            self.active = None
