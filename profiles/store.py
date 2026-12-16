"""Persistent profile records and settings."""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .errors import ProfileError

log = logging.getLogger(__name__)

SCHEMA_VERSION = 2
REPLACE_ATTEMPTS = 5


@dataclass
class Profile:
    name: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    input_folder: str = ""
    output_folder: str = ""
    encrypt: bool = False
    auto_lock_minutes: int = 0
    lock_on_exit: bool = True
    # True while decrypted files may be on disk.
    dirty: bool = False
    public_key: str = ""
    wrapped_key: dict = field(default_factory=dict)
    # Version 1 credentials, kept only until the first successful unlock.
    legacy: dict = field(default_factory=dict)
    # Version 1 salt, kept only while some files could not be converted.
    legacy_salt: str = ""

    @property
    def protected(self) -> bool:
        return bool(self.wrapped_key or self.legacy)

    @property
    def folders(self) -> list[Path]:
        return [Path(folder) for folder in (self.input_folder, self.output_folder) if folder]


class Store:
    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "profiles.json"
        self.backup_path = directory / "profiles.json.backup"
        self.v1_backup_path = directory / "profiles.v1.json"
        self.settings_path = directory / "settings.json"
        self.profiles: dict[str, Profile] = {}
        self.allowed_roots: list[str] = []
        self.allow_remote_management = False
        self.watchdog = True
        directory.mkdir(parents=True, exist_ok=True)
        self._load_settings()
        self._load_profiles()

    def _load_settings(self) -> None:
        if not self.settings_path.exists():
            self.save_settings()
            return
        settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.allowed_roots = [str(root) for root in settings.get("allowed_roots", [])]
        self.allow_remote_management = settings.get("allow_remote_management") is True
        self.watchdog = settings.get("watchdog", True) is True

    def save_settings(self) -> None:
        self._write(
            self.settings_path,
            {
                "allowed_roots": self.allowed_roots,
                "allow_remote_management": self.allow_remote_management,
                "watchdog": self.watchdog,
            },
        )

    def _load_profiles(self) -> None:
        if not self.path.exists() and not self.backup_path.exists():
            return
        data = self._read_profiles()
        if data.get("version") == SCHEMA_VERSION:
            self.profiles = {item["id"]: Profile(**item) for item in data["profiles"]}
        else:
            self._migrate_v1(data)

    def _read_profiles(self) -> dict:
        # The file holds the encryption keys: never replace an unreadable one with a blank.
        errors = []
        for path in (self.path, self.backup_path):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "profiles" in data:
                    return data
                errors.append(f"{path.name}: unexpected content")
            except (OSError, ValueError) as error:
                errors.append(f"{path.name}: {error}")
        raise RuntimeError("Could not read the profiles: " + "; ".join(errors))

    def _migrate_v1(self, data: dict) -> None:
        shutil.copy2(self.path if self.path.exists() else self.backup_path, self.v1_backup_path)
        for name, old in data["profiles"].items():
            profile = Profile(
                name=name,
                input_folder=old.get("input_folder", ""),
                output_folder=old.get("output_folder", ""),
                encrypt=bool(old.get("encrypt_folders") and old.get("encryption_salt")),
            )
            if old.get("password_hash"):
                profile.legacy = {
                    "password_hash": old["password_hash"],
                    "salt": old.get("salt", ""),
                    "encryption_salt": old.get("encryption_salt", ""),
                }
            self.profiles[profile.id] = profile
            for folder in profile.folders:
                if str(folder) not in self.allowed_roots:
                    self.allowed_roots.append(str(folder))
        self.save_settings()
        self.save()
        self.drop_v1_leftovers()
        log.info("[User Profiles] Migrated %d profiles from version 1", len(self.profiles))

    def drop_v1_leftovers(self) -> None:
        """Delete the weak version 1 password hashes once nothing depends on them."""
        if any(profile.legacy for profile in self.profiles.values()):
            return
        self.v1_backup_path.unlink(missing_ok=True)

    @staticmethod
    def _write(path: Path, data: dict) -> None:
        temporary = path.with_name(path.name + ".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        # Antivirus and sync clients can hold the file for a moment on Windows.
        for attempt in range(REPLACE_ATTEMPTS):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))

    def save(self) -> None:
        data = {
            "version": SCHEMA_VERSION,
            "profiles": [asdict(profile) for profile in self.profiles.values()],
        }
        try:
            self._write(self.path, data)
        except OSError as error:
            log.error("[User Profiles] Could not save %s: %s", self.path, error)
            raise ProfileError("Could not save the profiles", 500, "save_failed") from None
        try:
            self._write(self.backup_path, data)
        except OSError as error:
            log.warning("[User Profiles] Could not update %s: %s", self.backup_path, error)

    def commit(self, profile: Profile, **changes) -> None:
        """Change a profile only if the change reaches the disk.

        Files must never be encrypted with a key that exists only in memory.
        """
        previous = {name: getattr(profile, name) for name in changes}
        self._apply(profile, changes)
        try:
            self.save()
        except ProfileError:
            self._apply(profile, previous)
            raise

    @staticmethod
    def _apply(profile: Profile, values: dict) -> None:
        for name, value in values.items():
            setattr(profile, name, value)

    def get(self, profile_id: object) -> Profile:
        profile = self.profiles.get(profile_id) if isinstance(profile_id, str) else None
        if profile is None:
            raise ProfileError("Profile not found", 404, "not_found")
        return profile

    def add(self, profile: Profile) -> None:
        self.profiles[profile.id] = profile
        try:
            self.save()
        except ProfileError:
            del self.profiles[profile.id]
            raise

    def remove(self, profile_id: str) -> None:
        profile = self.profiles.pop(profile_id)
        try:
            self.save()
        except ProfileError:
            self.profiles[profile_id] = profile
            raise
