"""The whole database back in a lab that has just been set up, from what make export has written."""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial
from pathlib import Path

import pytest

from bobackup import compare
from bobackup.cli import REPO

from .conftest import NETWORK, ORACLE_IMAGE, PDB, Lab

SIMULATORS = ("cbs-sim-prod", "cbs-sim-test")


@pytest.fixture(scope="module", params=["", "-slim"], ids=["one-image", "two-images"])
def made_by(request: pytest.FixtureRequest) -> str:
    """The databases of both labs have the same identity when one image has made them, and different ones when
    the old lab goes back to the image that came before."""
    return f"{ORACLE_IMAGE}{request.param}"


def _answers(lab: Lab, simulator: str) -> bool:
    return lab.podman.exec(simulator, ["cbs-sim", "healthcheck"]).code == 0


@pytest.fixture
def simulators(lab: Lab) -> Iterator[None]:
    service = REPO / "services/cbs-sim"
    lab.podman.call(
        "build", "--quiet", "--tag", "cbs-sim", "--file", str(service / "Containerfile"), str(service)
    )
    accounts = lab.state / "accounts.json"
    accounts.write_text('[{"iban": "UA593999990000000002600100001", "balance": "2500000.00"}]')
    accounts.chmod(0o644)
    for name in SIMULATORS:
        lab.podman.call(
            *("run", "--detach", "--name", name, "--network", NETWORK),
            *(
                "--env",
                f"CBS_ENVIRONMENT={name.rpartition('-')[2]}",
                "--env",
                "CBS_DATABASE=/var/lib/cbs/ledger.db",
            ),
            *("--env", "CBS_ACCOUNTS_FILE=/etc/cbs/accounts.json", "--env", f"CBS_ADMIN_TOKEN={'x' * 24}"),
            *("--volume", f"{accounts}:/etc/cbs/accounts.json:ro", "cbs-sim"),
        )
        lab.wait_for(partial(_answers, lab, name))
    yield
    for name in SIMULATORS:
        lab.podman.remove(name)


def test_an_exported_backup_makes_a_new_lab_this_one(lab: Lab, simulators: None, tmp_path: Path) -> None:
    passphrase = tmp_path / "passphrase"
    passphrase.write_text("correct horse battery staple")
    lab.pay("in the old lab", 200)
    lab.backups.run()
    lab.pay("after its backup", 100)
    held = compare.contents(lab.oracle, PDB)
    lab.backups.export(tmp_path, passphrase)
    (exported,) = tmp_path.glob("*.gpg")
    # The newest control file knows the exported backup, whose files are not in the backup area.
    lab.backups.try_it()

    lab.remove_oracle()
    lab.start_oracle("AnotherSystem2")
    lab.backups.restore(exported, passphrase)

    assert compare.contents(lab.oracle, PDB) == held
    login = f'CONNECT system/"AnotherSystem2"@//localhost:1521/{PDB}'
    assert "yes" in lab.oracle.sql(f"{login}\nSELECT 'yes' FROM dual;")
    lab.pay("in the new lab", 5)
    lab.write_temporary_data()
    assert lab.oracle.shell("ls /opt/oracle/backup").split() == ["FREE"]
    lab.backups.try_it()
