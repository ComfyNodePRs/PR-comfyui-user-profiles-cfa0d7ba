import io
import os

import pytest

from profiles import crypto, vault

PRIVATE = crypto.generate_private_key()
PUBLIC = crypto.public_key_of(PRIVATE)


def encrypt(data: bytes) -> bytes:
    target = io.BytesIO()
    crypto.encrypt_stream(io.BytesIO(data), target, PUBLIC)
    return target.getvalue()


def decrypt(data: bytes, key: bytes = PRIVATE) -> bytes:
    target = io.BytesIO()
    crypto.decrypt_stream(io.BytesIO(data), target, key)
    return target.getvalue()


@pytest.mark.parametrize("size", [0, 1, 15, 16, 17, 4095, 4096, 4097, 12288, 12300])
def test_stream_round_trip_around_chunk_borders(monkeypatch, size):
    monkeypatch.setattr(crypto, "CHUNK_SIZE", 4096)
    data = os.urandom(size)
    encrypted = encrypt(data)
    assert decrypt(encrypted) == data
    assert size < 16 or data not in encrypted


def test_stream_detects_tampering(monkeypatch):
    monkeypatch.setattr(crypto, "CHUNK_SIZE", 64)
    encrypted = encrypt(os.urandom(64 * 3))
    record = 64 + crypto.TAG_SIZE
    start = crypto.HEADER_SIZE
    flipped = bytearray(encrypted)
    flipped[-1] ^= 1
    reordered = (
        encrypted[:start]
        + encrypted[start + record : start + 2 * record]
        + encrypted[start : start + record]
        + encrypted[start + 2 * record :]
    )
    for damaged in (bytes(flipped), encrypted[:-record], encrypted[: start + 5], reordered, b"", b"x" * 80):
        with pytest.raises(crypto.CorruptFile):
            decrypt(damaged)
    with pytest.raises(crypto.CorruptFile):
        decrypt(encrypted, crypto.generate_private_key())


def test_key_wrapping():
    wrapped = crypto.wrap_private_key(PRIVATE, "correct horse é")
    assert crypto.unwrap_private_key(wrapped, PUBLIC, "correct horse é") == PRIVATE
    with pytest.raises(crypto.WrongPassword):
        crypto.unwrap_private_key(wrapped, PUBLIC, "wrong")


def test_folder_round_trip(tmp_path):
    (tmp_path / "sub").mkdir()
    files = {tmp_path / "a.png": b"one", tmp_path / "sub" / "b.txt": b"two", tmp_path / "noext": b""}
    for path, data in files.items():
        path.write_bytes(data)
        os.utime(path, (1_700_000_000, 1_700_000_000))

    result = vault.lock([tmp_path, tmp_path / "sub"], PUBLIC)
    assert (result.processed, result.failures) == (3, [])
    assert not any(path.exists() for path in files)

    result = vault.unlock([tmp_path], PRIVATE)
    assert (result.processed, result.failures) == (3, [])
    for path, data in files.items():
        assert path.read_bytes() == data
        assert path.stat().st_mtime == 1_700_000_000
    assert not list(tmp_path.rglob("*.encrypted"))


def test_unlock_never_overwrites_a_different_file(tmp_path):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"private")
    vault.lock([tmp_path], PUBLIC)
    picture.write_bytes(b"new picture")
    vault.unlock([tmp_path], PRIVATE)
    assert picture.read_bytes() == b"new picture"
    assert (tmp_path / "a (1).png").read_bytes() == b"private"


def test_lock_never_overwrites_an_encrypted_file(tmp_path):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"first")
    vault.lock([tmp_path], PUBLIC)
    picture.write_bytes(b"second")
    vault.lock([tmp_path], PUBLIC)
    vault.unlock([tmp_path], PRIVATE)
    assert {path.read_bytes() for path in tmp_path.iterdir()} == {b"first", b"second"}


def test_crash_leftovers_are_cleaned_without_duplicates(tmp_path):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"data")
    vault.lock([tmp_path], PUBLIC)
    picture.write_bytes(b"data")  # crash after decrypting, before removing the encrypted copy
    (tmp_path / "b.png.cup-partial").write_bytes(b"half")
    vault.unlock([tmp_path], PRIVATE)
    assert [path.name for path in tmp_path.iterdir()] == ["a.png"]


def test_failed_removal_keeps_the_original_only(tmp_path, monkeypatch):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"data")

    def refuse(path):
        raise PermissionError("in use")

    monkeypatch.setattr(vault, "_remove", refuse)
    result = vault.lock([tmp_path], PUBLIC)
    assert [failure["file"] for failure in result.failures] == ["a.png"]
    assert [path.name for path in tmp_path.iterdir()] == ["a.png"]


def test_damaged_file_is_reported_and_kept(tmp_path):
    (tmp_path / "a.png").write_bytes(b"data")
    vault.lock([tmp_path], PUBLIC)
    encrypted = tmp_path / "a.png.encrypted"
    encrypted.write_bytes(encrypted.read_bytes()[:-1])
    result = vault.unlock([tmp_path], PRIVATE)
    assert len(result.failures) == 1
    assert [path.name for path in tmp_path.iterdir()] == ["a.png.encrypted"]


def test_foreign_file_with_the_same_suffix_survives(tmp_path):
    path = tmp_path / "notes.encrypted"
    path.write_bytes(b"not ours")
    vault.lock([tmp_path], PUBLIC)
    assert not path.exists()
    vault.unlock([tmp_path], PRIVATE)
    assert path.read_bytes() == b"not ours"


@pytest.mark.skipif(os.name == "nt", reason="Creating links needs extra rights on Windows")
def test_links_are_not_followed(tmp_path):
    outside = tmp_path / "outside"
    inside = tmp_path / "inside"
    outside.mkdir()
    inside.mkdir()
    (outside / "a.txt").write_bytes(b"safe")
    (inside / "folder").symlink_to(outside)
    (inside / "file.txt").symlink_to(outside / "a.txt")
    vault.lock([inside], PUBLIC)
    assert (outside / "a.txt").read_bytes() == b"safe"
