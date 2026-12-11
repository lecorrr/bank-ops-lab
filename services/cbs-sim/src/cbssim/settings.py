"""Configuration from CBS_* environment variables, validated at startup."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CBS_", frozen=True)

    environment: Literal["test", "prod"]
    database: Path = Field(description="SQLite file; its directory must be writable")
    accounts_file: Path = Field(description="JSON list of lab accounts loaded on first start")
    admin_token: SecretStr = Field(min_length=20, description="Bearer token for /admin/faults")
    port: int = Field(default=8080, ge=1024, le=65535)
