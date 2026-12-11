"""Integration tests need real services. On a laptop they skip when the service is not
configured; in the pipeline (CI is set) a missing service is a failure."""

from __future__ import annotations

import os

import pytest


def required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if value:
        return value
    if os.environ.get("CI"):
        pytest.fail(f"{name} is not set in the pipeline")
    pytest.skip(f"set {name} to run against a real service")
