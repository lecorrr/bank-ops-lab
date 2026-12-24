from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cbssim.app import create_app
from cbssim.settings import Settings
from tests.test_api import ADMIN, BLOCKED_PAYER, INTERNAL_PAYEE, PAYER, POOR_PAYER


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    accounts = tmp_path / "accounts.json"
    accounts.write_text(
        json.dumps(
            [
                {"iban": PAYER, "balance": "2500000.00"},
                {"iban": POOR_PAYER, "balance": "10.00"},
                {"iban": BLOCKED_PAYER, "balance": "500.00", "status": "BLOCKED"},
                {"iban": INTERNAL_PAYEE, "balance": "0.00"},
            ]
        )
    )
    settings = Settings(
        environment="test",
        database=tmp_path / "cbs.db",
        accounts_file=accounts,
        admin_token=ADMIN,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client
