from __future__ import annotations

from pathlib import Path

import pytest

from bodrill.errors import DrillError
from bodrill.lab import REPO, Lab


def test_an_environment_is_what_the_inventory_says(tmp_path: Path) -> None:
    prod = Lab(REPO, tmp_path).environment("prod")
    test = Lab(REPO, tmp_path).environment("test")

    assert (prod.web, prod.edge, prod.pdb, prod.rabbit_api) == (
        "https://bo.localhost:8443",
        "edge01",
        "BOPROD",
        "http://127.0.0.1:15672",
    )
    assert (test.backoffice, test.edge, test.pdb) == (
        "https://backoffice-test.localhost:9443",
        "test01",
        "BOTEST",
    )


def test_the_blocked_payee_is_on_the_block_list(tmp_path: Path) -> None:
    for name in ("prod", "test"):
        environment = Lab(REPO, tmp_path).environment(name)
        rules = (REPO / f"config/rules/{name}.json").read_text(encoding="utf-8")
        assert environment.blocked_payee.iban in rules
        assert environment.payee.iban not in rules


def test_a_missing_secret_names_the_file_and_who_creates_it(tmp_path: Path) -> None:
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets/oracle-sys").write_text("s3cret\n", encoding="utf-8")
    lab = Lab(REPO, tmp_path)

    assert lab.secret("oracle-sys") == "s3cret"
    with pytest.raises(DrillError, match=r"secrets/nobody is missing; make lab creates it"):
        lab.secret("nobody")
