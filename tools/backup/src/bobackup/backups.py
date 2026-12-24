"""What each command does, from the first check to what it says at the end."""

from __future__ import annotations

import fcntl
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from bobackup import nightly, offsite, proof, rows, whole
from bobackup.copy import Copy
from bobackup.errors import BackupError, OracleError
from bobackup.oracle import Instance
from bobackup.podman import Done, Podman
from bobackup.records import Trial, Trials
from bobackup.report import report

ENVIRONMENTS = {"prod": "BOPROD", "test": "BOTEST"}
_ORACLE = "oracle"
_SIMULATORS = tuple(f"cbs-sim-{environment}" for environment in ENVIRONMENTS)
_ARCHIVE = "ALTER SYSTEM ARCHIVE LOG CURRENT;"

type Guard = Callable[[], Done]


def _now() -> datetime:
    return datetime.now(tz=UTC).astimezone()


class Backups:
    def __init__(
        self,
        podman: Podman,
        state: Path,
        guard: Guard,
        say: Callable[[str], None] = print,
        now: Callable[[], datetime] = _now,
    ) -> None:
        self._podman = podman
        self._state = state
        self._directory = state / "backups"
        self._guard = guard
        self._say = say
        self._now = now
        self._oracle = Instance(podman, _ORACLE)
        self._copy = Copy(podman)
        self._trials = Trials(self._directory / "trials")

    @property
    def copied(self) -> Instance:
        """The restored copy, while there is one."""
        return self._copy.instance

    # Made every night, and tried every week

    def run(self, older_than: int | None = None) -> None:
        """Backs everything up, unless there is a backup that is younger than so many hours."""
        self._require_oracle()
        age = nightly.hours_since(self._oracle)
        if older_than is not None and age is not None and age < older_than:
            self._say(f"The last backup is {age} h old.")
            return
        with self._alone():
            self._say("Backing up, which takes a minute or two.")
            made = nightly.back_up(self._oracle)
            self._say(
                f"{_size(made.read_bytes)} of the database read in {_minutes(made.seconds)},"
                f" {_size(made.written_bytes)} written."
            )
            running = [name for name in _SIMULATORS if self._podman.runs(name)]
            nightly.back_up_ledgers(running, self._directory / "ledgers", self._now(), self._save_ledger)

    def try_it(self, older_than: int | None = None) -> None:
        """Restores the backup and compares, unless it has gone well within so many hours."""
        good = self._trials.last_good()
        if older_than is not None and good is not None:
            age = round((self._now() - good.ended_at).total_seconds() / 3600)
            if age < older_than:
                self._say(f"The last good trial restore is {age} h old.")
                self._tell_zabbix()
                return
        self._require_oracle()
        room = self._guard()
        if room.code != 0:
            if older_than is None:
                raise BackupError(room.out.strip())
            self._say(f"Not now: {room.out.strip().splitlines()[0]}")
            return
        with self._alone():
            self._try()

    def _try(self) -> None:
        self._say("Restoring the backup into a container of its own, which takes some minutes.")
        began, result, problem = self._now(), None, None
        try:
            result = proof.prove(self._oracle, self._copy, self._podman.image_of(_ORACLE))
        except BackupError as e:
            problem = str(e)
        finally:
            self._copy.remove()
        self._trials.add(
            Trial(
                began_at=began,
                ended_at=self._now(),
                seconds=result.seconds if result else None,
                rows=result.rows if result else {},
                problem=problem,
            )
        )
        self._tell_zabbix()
        if result is None:
            raise BackupError(f"the backup is not worth anything as it is: {problem}")
        held = ", ".join(f"{pdb} with {count} rows" for pdb, count in result.rows.items())
        self._say(f"Restored in {_minutes(result.seconds)}, and everything was there: {held}.")

    def list(self) -> None:
        self._require_oracle()
        age = nightly.hours_since(self._oracle)
        self._say(f"Last backup: {'none' if age is None else f'{age} h ago'}")
        since = nightly.goes_back_to(self._oracle)
        if since:
            self._say(f"Any moment can be restored since {_local(since)}.")
        for trial in self._trials.all()[-10:]:
            how = trial.problem or f"good, restored in {_minutes(trial.seconds or 0)}"
            self._say(f"Trial restore {_local(trial.began_at)}: {how}")

    # A copy of how it was, beside the lab

    def copy(self, moment: datetime) -> None:
        """Leaves a restored copy running, for somebody to look into."""
        if moment > self._now():
            raise BackupError(f"{_local(moment)} has not been yet")
        self._require_oracle()
        room = self._guard()
        if room.code != 0:
            raise BackupError(room.out.strip())
        with self._alone():
            self._say(f"Restoring the database as it was at {_local(moment)}, which takes some minutes.")
            self._oracle.sql(_ARCHIVE)
            self._copy.create(self._podman.image_of(_ORACLE))
            try:
                self._copy.restore(_time(moment))
            except BackupError:
                self._copy.remove()
                raise
        self._say("It is there: make copy-sql ENV=prod opens it, and make copy-end removes it.")

    def rows(self, environment: str, table: str) -> None:
        """Brings the rows that a table has in the copy and not here."""
        self._require_oracle()
        if not self._podman.runs(self._copy.instance.container):
            raise BackupError("there is no copy: make copy AT='2026-12-24 14:02' makes one")
        before, after = rows.bring_back(
            self._podman, self._oracle, self._copy.instance, ENVIRONMENTS[environment], table
        )
        self._say(f"{table} on {environment}: {after - before} rows are back, {after} in all.")

    def end(self) -> None:
        self._copy.remove()
        self._say("The copy is gone.")

    # The whole database, in place

    def restore(self, source: Path | None, passphrase: Path | None = None) -> None:
        """Replaces the database, from the backup area or from an exported file, as far as the logs go. Who
        calls this has asked. It takes no earlier moment: core banking would not go back with it."""
        self._require_oracle()
        password = (self._state / "secrets/oracle-sys").read_text(encoding="utf-8").strip()
        with self._alone(), tempfile.TemporaryDirectory(dir=self._made(self._directory)) as unpacked:
            files = Path(unpacked)
            if source is None:
                self._archive_what_is_left()
                origin = whole.backup_area(self._oracle)
            else:
                offsite.unpack(source, files, passphrase)
                origin = offsite.give(self._podman, self._oracle, files)
            self._say("Restoring the database, which takes some minutes. Nothing answers until then.")
            whole.restore(self._oracle, origin, password)
            for ledger in files.glob("cbs-sim-*.db"):
                self._podman.load(ledger.stem, ["cbs-sim", "load"], ledger)
            self._say("It is open again. Backing it up, as its history has begun anew.")
            nightly.back_up(self._oracle)
            if source is not None:
                offsite.clean_up(self._oracle)
                self._say(
                    "The applications still have the passwords of this lab. make middleware apps gives the"
                    " database the same ones, and the schema that their release needs."
                )

    def _archive_what_is_left(self) -> None:
        """The last changes are in the logs that Oracle is still writing. A database that is too broken to
        archive them keeps what it has."""
        try:
            self._oracle.sql(_ARCHIVE)
        except OracleError as e:
            self._say(f"The newest changes are not in the backup area: {e}")

    def export(self, directory: Path, passphrase: Path | None = None) -> None:
        """Writes one encrypted file for another disk."""
        if not directory.is_dir():
            raise BackupError(f"{directory} is not a directory")
        self._require_oracle()
        target = directory / f"bank-ops-lab-{self._now():%Y%m%d-%H%M}.tar.gpg"
        with self._alone(), tempfile.TemporaryDirectory(dir=self._made(self._directory)) as staged:
            files = Path(staged)
            self._say("Backing up, which takes a minute or two. gpg then asks for a passphrase.")
            offsite.make(self._podman, self._oracle, files)
            for simulator in _SIMULATORS:
                self._save_ledger(simulator, files / f"{simulator}.db")
            offsite.pack(files, target, passphrase)
        self._say(f"{target}, {_size(target.stat().st_size)}. It is worth nothing without the passphrase.")

    # What they share

    def _require_oracle(self) -> None:
        if not self._podman.runs(_ORACLE):
            raise BackupError("Oracle does not run: make up")

    def _save_ledger(self, simulator: str, path: Path) -> None:
        self._podman.save(simulator, ["cbs-sim", "dump"], path)

    def _tell_zabbix(self) -> None:
        refused = report(self._podman, self._trials)
        if refused:
            self._say(f"Zabbix does not know about it: {refused}")

    @staticmethod
    def _made(directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return directory

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """RMAN and the copy are one at a time, whoever starts them."""
        with (self._made(self._directory) / "lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise BackupError("another backup or restore is at work") from e
            yield


def _time(moment: datetime) -> str:
    """For SET UNTIL. The clock of the database is UTC."""
    return f"TIME \"TO_DATE('{moment.astimezone(UTC):%Y-%m-%d %H:%M:%S}', 'YYYY-MM-DD HH24:MI:SS')\""


def _local(moment: datetime) -> str:
    return f"{moment.astimezone():%Y-%m-%d %H:%M}"


def _minutes(seconds: int) -> str:
    return f"{seconds} s" if seconds < 90 else f"{seconds // 60} min {seconds % 60} s"


def _size(number: int) -> str:
    return f"{number / 2**30:.1f} GB" if number >= 2**30 else f"{number / 2**20:.0f} MB"


def memory_guard(run: Callable[[Sequence[str], str], Done], repo: Path) -> Guard:
    """The rule of make up and make okd-up, for what the copy uses once it is open."""
    script = repo / "tools/okd/src/okdtools/memory.py"
    argv = ["/usr/bin/python3", "-I", str(script), "guard", "--for", "the restored copy"]
    return lambda: run([*argv, "--need-mib", "2300", "--headroom-mib", "2048"], "")
