"""Locks and unlocks the files inside a profile's folders."""

from __future__ import annotations

import filecmp
import os
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from cryptography.fernet import Fernet

from . import crypto, legacy

ENCRYPTED_SUFFIX = ".encrypted"
PARTIAL_SUFFIX = ".cup-partial"
REMOVE_ATTEMPTS = 5
JUNCTION_TAG = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)

Progress = Callable[[int, int, str], None]
Interrupt = Callable[[], None]


@dataclass
class Result:
    processed: int = 0
    failures: list[dict] = field(default_factory=list)

    def fail(self, path: Path, error: Exception) -> None:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        self.failures.append({"file": path.name, "error": reason or type(error).__name__})

    def merge(self, other: Result) -> None:
        self.processed += other.processed
        self.failures += other.failures


def _is_link(path: str) -> bool:
    # os.path.isjunction only exists from Python 3.12.
    try:
        status = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(status.st_mode) or getattr(status, "st_reparse_tag", 0) == JUNCTION_TAG


def _walk(roots: list[Path]) -> Iterator[Path]:
    """Yield every regular file once, without following links out of the roots."""
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for current, directories, names in os.walk(root):
            directories[:] = [d for d in directories if not _is_link(os.path.join(current, d))]
            for name in names:
                path = os.path.join(current, name)
                key = os.path.normcase(os.path.abspath(path))
                if key not in seen and not os.path.islink(path) and os.path.isfile(path):
                    seen.add(key)
                    yield Path(path)


def _read_prefix(path: Path) -> bytes:
    with path.open("rb") as stream:
        return stream.read(len(crypto.MAGIC))


def _is_encrypted(path: Path) -> bool:
    if path.suffix != ENCRYPTED_SUFFIX:
        return False
    prefix = _read_prefix(path)
    return prefix == crypto.MAGIC or prefix.startswith(legacy.FERNET_PREFIX)


def _available_path(path: Path) -> Path:
    candidate, index = path, 1
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        index += 1
    return candidate


def _remove(path: Path) -> None:
    # Windows refuses to delete files that a viewer or antivirus still holds open.
    for attempt in range(REMOVE_ATTEMPTS):
        try:
            path.unlink()
            return
        except PermissionError:
            if attempt == REMOVE_ATTEMPTS - 1:
                raise
            time.sleep(0.1 * (attempt + 1))


class _InterruptibleReader:
    """Lets a long conversion stop between chunks by raising from the callback."""

    def __init__(self, stream, interrupt: Interrupt):
        self._stream = stream
        self._interrupt = interrupt

    def read(self, size: int = -1) -> bytes:
        self._interrupt()
        return self._stream.read(size)


def _convert(source: Path, target: Path, convert: Callable) -> Path:
    """Write the converted copy durably, then remove the source.

    A crash at any point leaves at least one complete copy on disk.
    """
    partial = target.with_name(target.name + PARTIAL_SUFFIX)
    times = source.stat()
    try:
        with source.open("rb") as reader, partial.open("wb") as writer:
            convert(reader, writer)
            writer.flush()
            os.fsync(writer.fileno())
        os.utime(partial, ns=(times.st_atime_ns, times.st_mtime_ns))
        if target.exists():
            if filecmp.cmp(partial, target, shallow=False):
                partial.unlink()
                _remove(source)
                return target
            target = _available_path(target)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    try:
        _remove(source)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    return target


def encrypt_file(path: Path, public_key: bytes, interrupt: Interrupt | None = None) -> Path:
    def target_of(source: Path) -> Path:
        return source.with_name(source.name + ENCRYPTED_SUFFIX)

    # Never overwrite an encrypted file that shares the name: it may be another picture.
    if target_of(path).exists():
        renamed, index = path, 1
        while renamed.exists() or target_of(renamed).exists():
            renamed = path.with_name(f"{path.stem} ({index}){path.suffix}")
            index += 1
        path = path.rename(renamed)

    def convert(reader, writer):
        if interrupt:
            reader = _InterruptibleReader(reader, interrupt)
        crypto.encrypt_stream(reader, writer, public_key)

    return _convert(path, target_of(path), convert)


def decrypt_file(path: Path, private_key: bytes | None, legacy_cipher: Fernet | None = None) -> Path:
    if private_key and _read_prefix(path) == crypto.MAGIC:
        def convert(reader, writer):
            crypto.decrypt_stream(reader, writer, private_key)
    elif legacy_cipher is not None:
        def convert(reader, writer):
            writer.write(legacy.decrypt(legacy_cipher, reader.read()))
    else:
        raise crypto.CorruptFile("Encrypted with an unknown key")
    return _convert(path, path.with_name(path.name[: -len(ENCRYPTED_SUFFIX)]), convert)


def _run(files: list[Path], action: Callable[[Path], object], progress: Progress | None) -> Result:
    result = Result()
    for index, path in enumerate(files, start=1):
        if progress:
            progress(index, len(files), path.name)
        try:
            action(path)
            result.processed += 1
        except (OSError, crypto.CorruptFile) as error:
            result.fail(path, error)
    return result


def _remove_partials(roots: list[Path]) -> None:
    for path in list(_walk(roots)):
        if path.name.endswith(PARTIAL_SUFFIX):
            try:
                path.unlink()
            except OSError:
                pass


def lock(
    roots: list[Path],
    public_key: bytes,
    progress: Progress | None = None,
    interrupt: Interrupt | None = None,
) -> Result:
    _remove_partials(roots)
    files, unreadable = [], Result()
    for path in _walk(roots):
        try:
            if not _is_encrypted(path):
                files.append(path)
        except OSError as error:
            unreadable.fail(path, error)
    result = _run(files, lambda path: encrypt_file(path, public_key, interrupt), progress)
    result.merge(unreadable)
    return result


def unlock(
    roots: list[Path],
    private_key: bytes | None,
    legacy_cipher: Fernet | None = None,
    progress: Progress | None = None,
) -> Result:
    _remove_partials(roots)
    files, unreadable = [], Result()
    for path in _walk(roots):
        try:
            if _is_encrypted(path):
                files.append(path)
        except OSError as error:
            unreadable.fail(path, error)
    result = _run(files, lambda path: decrypt_file(path, private_key, legacy_cipher), progress)
    result.merge(unreadable)
    return result


def has_files(roots: list[Path]) -> bool:
    return next(_walk(roots), None) is not None


def has_encrypted_files(roots: list[Path]) -> bool:
    return any(_is_encrypted(path) for path in _walk(roots))
