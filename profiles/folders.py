"""Decides which folders a profile may use.

Profiles redirect ComfyUI's input and output and can encrypt whole folders, so an
unrestricted path would let any API client read or lock arbitrary files.
"""

from __future__ import annotations

import os
from pathlib import Path

from .errors import ProfileError


def _normalize(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def contains(parent: str | Path, child: str | Path) -> bool:
    parent, child = _normalize(parent), _normalize(child)
    try:
        return os.path.commonpath([parent, child]) == parent
    except ValueError:  # different drives
        return False


def overlaps(first: str | Path, second: str | Path) -> bool:
    return contains(first, second) or contains(second, first)


class FolderPolicy:
    def __init__(self, base: Path, defaults: list[Path], vaults: Path, extra_roots: list[str]):
        self.base = base
        self.defaults = defaults
        self.vaults = vaults
        self.extra_roots = extra_roots

    @property
    def roots(self) -> list[Path]:
        return [self.vaults, *self.defaults, *(Path(root) for root in self.extra_roots)]

    def check_lockable(self, folder: Path) -> None:
        """Refuse folders whose encryption would break ComfyUI or the system."""
        resolved = Path(os.path.realpath(folder))
        if resolved == Path(resolved.anchor):
            raise ProfileError("A whole drive cannot be used as a profile folder")
        for shared in (self.base, self.vaults, Path.home(), *self.defaults):
            if contains(resolved, os.path.realpath(shared)):
                raise ProfileError(f"'{folder}' is shared. Choose a dedicated subfolder")

    def check_private(self, folder: Path) -> None:
        """Refuse folders that ComfyUI serves to everyone while the profile is locked."""
        self.check_lockable(folder)
        resolved = os.path.realpath(folder)
        for shared in self.defaults:
            if contains(os.path.realpath(shared), resolved):
                raise ProfileError(
                    f"'{folder}' is inside ComfyUI's own folders, which stay readable while the "
                    "profile is locked. Leave the field empty or choose a folder outside them"
                )

    def _require_allowed(self, folder: Path) -> None:
        # Compare the text first: touching a network path could leak Windows credentials.
        allowed = any(contains(root, folder) for root in self.roots) and any(
            contains(os.path.realpath(root), os.path.realpath(folder)) for root in self.roots
        )
        if not allowed:
            raise ProfileError(
                f"'{folder}' is outside the allowed folders. Add it to \"allowed_roots\" in "
                "user/user_profiles/settings.json and restart ComfyUI",
                403,
                "folder_not_allowed",
            )

    def resolve(self, value: str, *, private: bool) -> str:
        value = value.strip()
        if not value:
            return ""
        if not os.path.isabs(value) or "\0" in value:
            raise ProfileError("Use a full folder path")
        folder = Path(os.path.abspath(value))
        self._require_allowed(folder)
        if private:
            self.check_private(folder)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ProfileError(f"Cannot create the folder: {error.strerror}") from None
        return str(folder)

    def browse(self, value: str) -> dict:
        if not value:
            unique = {_normalize(root): str(root) for root in self.roots if root.is_dir()}
            return {
                "path": "",
                "parent": None,
                "folders": [{"name": root, "path": root} for root in unique.values()],
            }
        if "\0" in value:
            raise ProfileError("Use a full folder path")
        folder = Path(os.path.abspath(value))
        self._require_allowed(folder)
        try:
            with os.scandir(folder) as entries:
                names = sorted(
                    (e.name for e in entries if e.is_dir() and not e.name.startswith(".")),
                    key=str.casefold,
                )
        except OSError as error:
            raise ProfileError(f"Cannot open the folder: {error.strerror}") from None
        at_root = any(_normalize(root) == _normalize(folder) for root in self.roots)
        return {
            "path": str(folder),
            "parent": "" if at_root else str(folder.parent),
            "folders": [{"name": name, "path": str(folder / name)} for name in names],
        }
