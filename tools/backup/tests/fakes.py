"""Podman as the lab's desktop has it, without a container behind it."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from bobackup.podman import Done, Podman

AUTOBACKUP = "/opt/oracle/backup/FREE/autobackup/2026_12_24/o1_mf_s_1221_abc_.bkp"
# What RMAN writes when it restores the parameters.
PARAMETERS = """\
FREE.__db_cache_size=620756992
FREE.__sga_target=1610612736
*._enable_memory_protection_keys=FALSE
*.archive_lag_target=900
*.compatible='23.6.0'
*.control_files='/opt/oracle/oradata/FREE/control01.ctl','/opt/oracle/oradata/FREE/control02.ctl'
*.db_name='FREE'
*.db_recovery_file_dest='/opt/oracle/backup'
*.db_recovery_file_dest_size=21474836480
*.enable_pluggable_database=TRUE
*.job_queue_processes=1
*.sga_target=1536M
"""


class FakePodman(Podman):
    """Answers with what a test has said, and writes down what each container was asked."""

    def __init__(self) -> None:
        super().__init__(self._answer)
        self.running = {"oracle", "mon01", "cbs-sim-prod", "cbs-sim-test"}
        self.asked: list[tuple[str, str]] = []
        self.calls: list[list[str]] = []
        self.loaded: list[tuple[str, str]] = []
        self._answers: list[tuple[str, str, list[Done]]] = []
        self.on("oracle", r"MAX\(end_time\)", '"30"')
        self.on("oracle", r"MIN\(j\.end_time\)", '"2026-12-18 01:02:03"')
        self.on("oracle", r"ORDER BY session_key DESC", '"COMPLETED","95","3221225472","524288000"')
        self.on("oracle", r"cdb_users", '"BOPROD"\n"BOTEST"')
        self.on("oracle", r"current_scn", '"5000"')
        self.on("oracle.*", r"dba_tab_columns", '"DOCUMENTS","ID","NUMBER"\n"DOCUMENTS","PURPOSE","VARCHAR2"')
        self.on("oracle.*", r"ORA_HASH", '"DOCUMENTS","12","77"')
        self.on("oracle-restored", r"ls -t", AUTOBACKUP)
        self.on("oracle", r"ls -t", AUTOBACKUP)
        self.on("oracle-restored", r"cat .*backup\.ora", PARAMETERS)
        self.on(
            "oracle-restored", r"v\$datafile", '"/opt/oracle/oradata/FREE"\n"/opt/oracle/oradata/FREE/BOPROD"'
        )
        self.on("oracle.*", r"open_mode = 'MOUNTED'", '"BOPROD"')
        self.on("oracle.*", r"open_mode = 'READ WRITE'", '"BOPROD"')
        self.on(
            "oracle.*", r"SELECT name FROM v\$tempfile;$", '"/data/temp01.dbf"\n"/data/BOPROD/temp01.dbf"'
        )
        self.on("oracle.*", r"dba_temp_files", '"/data/temp01.dbf"')

    def on(self, container: str, asked: str, *answers: str | Done) -> None:
        """What a container answers to a script, once each when there are several. The newest rule counts."""
        done = [answer if isinstance(answer, Done) else Done(0, answer + "\n") for answer in answers]
        self._answers.insert(0, (container, asked, done))

    def scripts(self, container: str) -> list[str]:
        return [script for asked, script in self.asked if asked == container]

    def save(self, container: str, argv: Sequence[str], path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{' '.join(argv)} in {container}")

    def load(self, container: str, argv: Sequence[str], path: Path) -> None:
        self.loaded.append((container, path.read_text()))

    def _answer(self, argv: Sequence[str], stdin: str) -> Done:
        self.calls.append(list(argv))
        match list(argv[1:]):
            case ["container", "inspect", "--format", "{{.State.Running}}", name]:
                return Done(0, "true\n") if name in self.running else Done(125, "", "no such container")
            case ["container", "inspect", *_]:
                return Done(0, "docker.io/gvenzl/oracle-free:23.26.4\n")
            case ["exec", "-i", *rest]:
                while rest[0] == "--env":
                    rest = rest[2:]
                container, tool, *arguments = rest
                if tool in {"sqlplus", "rman", "zabbix_sender"}:
                    script = stdin
                else:
                    script = arguments[1] if tool == "sh" else " ".join([tool, *arguments])
                self.asked.append((container, script.strip()))
                return self._to(container, script.strip())
            case ["run", *_]:
                self.running.add("oracle-restored")
            case ["rm", *_]:
                self.running.discard("oracle-restored")
        return Done(0, "")

    def _to(self, container: str, script: str) -> Done:
        for who, what, answers in self._answers:
            if re.fullmatch(who, container) and re.search(what, script, re.S):
                return answers.pop(0) if len(answers) > 1 else answers[0]
        return Done(0, "")
