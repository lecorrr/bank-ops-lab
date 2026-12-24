"""A backup to keep somewhere else: one encrypted file with everything that makes a new lab this one again.
The passphrase is yours. The lab does not keep it, because a copy beside the lab is lost with it."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tarfile
from pathlib import Path

from bobackup.copy import BACKUPS
from bobackup.errors import BackupError
from bobackup.oracle import Instance
from bobackup.podman import Podman
from bobackup.whole import REPLACED, Source

DIRECTORY = f"{BACKUPS}/export"
SOURCE = Source(DIRECTORY, f"{DIRECTORY}/control.bkp", from_elsewhere=True)
_CHECKSUMS = "sha256.json"
_TAG = "TAG 'OFFSITE'"
_CURRENT_LOG = "SELECT TO_CHAR(sequence#) FROM v$log WHERE status = 'CURRENT'"


def make(podman: Podman, oracle: Instance, into: Path) -> None:
    """Lets RMAN back the database up into files of their own and copies them into the directory."""
    oracle.shell(f"rm -rf {DIRECTORY} && mkdir -p {DIRECTORY}")
    (first,) = oracle.row(_CURRENT_LOG)
    oracle.rman(f"""
BACKUP AS COMPRESSED BACKUPSET CHECK LOGICAL DATABASE FORMAT '{DIRECTORY}/data-%U' {_TAG};
ALTER SYSTEM ARCHIVE LOG CURRENT;
BACKUP AS COMPRESSED BACKUPSET ARCHIVELOG FROM SEQUENCE {first} FORMAT '{DIRECTORY}/logs-%U' {_TAG};
BACKUP CURRENT CONTROLFILE FORMAT '{SOURCE.control_file}' {_TAG};
""")
    for name in oracle.shell(f"ls {DIRECTORY}").split():
        podman.save(oracle.container, ["cat", f"{DIRECTORY}/{name}"], into / name)
    clean_up(oracle)


def clean_up(oracle: Instance) -> None:
    # DELETE BACKUP TAG would do both at once. In 23.26.4 it ends with an internal error (RMAN-00600, 8534).
    oracle.shell(f"rm -rf {DIRECTORY} {REPLACED}")
    # RMAN finds out that the files are gone, and no restore asks for them.
    oracle.rman("CROSSCHECK BACKUP;")


def give(podman: Podman, oracle: Instance, directory: Path) -> Source:
    """Puts the files of the database where make() had them."""
    oracle.shell(f"rm -rf {DIRECTORY} && mkdir -p {DIRECTORY}")
    for path in sorted(directory.glob("*")):
        if path.name.startswith(("data-", "logs-", "control.")):
            podman.load(oracle.container, ["sh", "-c", f"cat > {DIRECTORY}/{path.name}"], path)
    return SOURCE


def pack(directory: Path, target: Path, passphrase_file: Path | None = None) -> None:
    """Writes every file of the directory into one encrypted archive, with their checksums."""
    files = sorted(path for path in directory.iterdir() if path.is_file())
    checksums = directory / _CHECKSUMS
    checksums.write_text(json.dumps({path.name: _sha256(path) for path in files}, indent=2) + "\n")
    unfinished = target.with_name(target.name + ".new")
    with unfinished.open("wb") as encrypted:
        gpg = subprocess.Popen(
            ["gpg", *_options(passphrase_file), "--symmetric", "--cipher-algo", "AES256", "--output", "-"],
            stdin=subprocess.PIPE,
            stdout=encrypted,
        )
        assert gpg.stdin is not None  # noqa: S101 (it is a pipe)
        with gpg.stdin, tarfile.open(fileobj=gpg.stdin, mode="w|") as archive:
            for path in [checksums, *files]:
                archive.add(path, arcname=path.name)
        code = gpg.wait()
    if code != 0:
        unfinished.unlink()
        raise BackupError("gpg has not encrypted the backup")
    unfinished.replace(target)


def unpack(source: Path, directory: Path, passphrase_file: Path | None = None) -> None:
    """The files of an archive that pack() has written, each one checked."""
    gpg = subprocess.Popen(
        ["gpg", *_options(passphrase_file), "--decrypt", str(source)], stdout=subprocess.PIPE
    )
    assert gpg.stdout is not None  # noqa: S101 (it is a pipe)
    try:
        with gpg.stdout, tarfile.open(fileobj=gpg.stdout, mode="r|") as archive:
            archive.extractall(directory, filter="data")
    except tarfile.TarError as e:
        gpg.wait()
        raise BackupError(f"{source} cannot be read: {e}") from e
    if gpg.wait() != 0:
        raise BackupError(f"gpg has not decrypted {source}")
    try:
        checksums = json.loads((directory / _CHECKSUMS).read_text())
    except (OSError, ValueError) as e:
        raise BackupError(f"{source} is not a backup of the lab") from e
    damaged = [
        name
        for name, expected in checksums.items()
        if not (directory / name).is_file() or _sha256(directory / name) != expected
    ]
    if damaged:
        raise BackupError(f"{source} is damaged: {', '.join(damaged)}")


def _options(passphrase_file: Path | None) -> list[str]:
    if passphrase_file is None:
        return ["--quiet"]
    return ["--quiet", "--batch", "--pinentry-mode", "loopback", "--passphrase-file", str(passphrase_file)]


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
