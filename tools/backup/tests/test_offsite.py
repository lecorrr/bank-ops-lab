from __future__ import annotations

from pathlib import Path

import pytest

from bobackup.errors import BackupError
from bobackup.offsite import pack, unpack


@pytest.fixture
def passphrase(tmp_path: Path) -> Path:
    path = tmp_path / "passphrase"
    path.write_text("correct horse battery staple")
    return path


def packed(tmp_path: Path, passphrase: Path) -> Path:
    files = tmp_path / "files"
    files.mkdir()
    (files / "data-1").write_bytes(b"blocks" * 1000)
    (files / "control.bkp").write_bytes(b"control file")
    pack(files, tmp_path / "backup.tar.gpg", passphrase)
    return tmp_path / "backup.tar.gpg"


def test_what_is_packed_comes_out_again(tmp_path: Path, passphrase: Path) -> None:
    archive = packed(tmp_path, passphrase)
    out = tmp_path / "out"
    out.mkdir()
    unpack(archive, out, passphrase)
    assert (out / "data-1").read_bytes() == b"blocks" * 1000
    assert (out / "control.bkp").read_bytes() == b"control file"


@pytest.mark.parametrize("cut", [-200, 40])
def test_a_file_that_has_lost_its_end_is_refused(tmp_path: Path, passphrase: Path, cut: int) -> None:
    archive = packed(tmp_path, passphrase)
    archive.write_bytes(archive.read_bytes()[:cut])
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(BackupError):
        unpack(archive, out, passphrase)


def test_another_passphrase_opens_nothing(tmp_path: Path, passphrase: Path) -> None:
    archive = packed(tmp_path, passphrase)
    passphrase.write_text("another")
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(BackupError):
        unpack(archive, out, passphrase)
    assert list(out.iterdir()) == []
