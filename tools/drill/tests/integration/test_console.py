"""What make sql and make dba open. The script calls podman, and in the pipeline Docker runs Oracle, in a
container with the same name: a podman that hands everything on to Docker comes first in the path."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from bodrill.lab import REPO

from .conftest import required_env

WHEN_WAS_IT_MADE = "SELECT owner, object_name, created FROM dba_objects WHERE object_name = 'DOCUMENTS';"

type Ask = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def ask(tmp_path: Path) -> Ask:
    right = required_env("TEST_ORACLE_SUPPORT_PASSWORD")
    podman = tmp_path / "bin/podman"
    podman.parent.mkdir()
    podman.write_text('#!/bin/sh\nexec docker "$@"\n')
    podman.chmod(0o755)
    secret = tmp_path / "bank-ops-lab/secrets/test-db-support"
    secret.parent.mkdir(parents=True)

    def run(statement: str, *options: str, content: str = right) -> subprocess.CompletedProcess[str]:
        secret.write_text(content)
        return subprocess.run(
            [REPO / "tools/console.sh", "test", *options],
            input=f"{statement}\n",
            env={
                **os.environ,
                "XDG_DATA_HOME": str(tmp_path),
                "PATH": f"{podman.parent}:{os.environ['PATH']}",
            },
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    return run


@pytest.mark.parametrize(("options", "prompt"), [((), "BOTEST> "), (("--dba",), "BOTEST as DBA> ")])
def test_the_console_prints_a_row_on_one_line_and_a_date_with_its_time(
    ask: Ask, options: tuple[str, ...], prompt: str
) -> None:
    answer = ask(WHEN_WAS_IT_MADE, *options)

    assert answer.returncode == 0, answer.stdout + answer.stderr
    assert re.search(r"^BO_OWNER +DOCUMENTS +20\d\d-\d\d-\d\d \d\d:\d\d:\d\d", answer.stdout, re.M)
    assert re.search(f"^{prompt}", answer.stdout, re.M)
    # SQL*Plus goes on after a setting that it does not know, and only prints SP2.
    assert not re.search("SP2-|ORA-", answer.stdout)


def test_make_sql_changes_no_payment(ask: Ask) -> None:
    refused = ask("UPDATE bo_owner.documents SET status = status;")

    assert re.search("ORA-(01031|41900)", refused.stdout), refused.stdout


def test_the_password_is_nowhere_afterwards(ask: Ask) -> None:
    assert ask(WHEN_WAS_IT_MADE).returncode == 0
    assert ask(WHEN_WAS_IT_MADE, content="another").returncode != 0

    left = ask("HOST ls /tmp").stdout
    assert "console.sql" in left
    assert "login" not in left
