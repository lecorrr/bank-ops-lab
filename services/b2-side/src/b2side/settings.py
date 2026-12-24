"""Configuration from B2_* environment variables, validated once at startup."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="B2_", frozen=True)

    environment: Literal["test", "prod"]

    db_dsn: str = Field(pattern=r"^[A-Za-z0-9.-]+:\d{1,5}/[A-Za-z0-9_.]+$", description="host:port/service")
    db_user: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,29}$")
    db_password: SecretStr
    db_schema: str = Field(default="BO_OWNER", pattern=r"^[A-Z][A-Z0-9_]{0,29}$")
    db_pool_max: int = Field(default=4, ge=1, le=32)

    amqp_urls: SecretStr = Field(description="comma-separated amqp:// URLs, tried in order at startup")
    amqp_exchange: str = "bo.documents"
    queue_submitted: str = "b2.submitted"
    queue_accepted: str = "b2.accepted"
    prefetch: int = Field(default=10, ge=1, le=200)

    consul_url: HttpUrl
    consul_token: SecretStr
    rules_key: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.-]*$")

    cbs_url: HttpUrl
    cbs_timeout_s: float = Field(default=5.0, gt=0, le=60)

    relay_batch_size: int = Field(default=50, ge=1, le=500)
    relay_interval_s: float = Field(default=1.0, gt=0, le=60)
    #: The worker answers within seconds, and Zabbix reports a payment that has waited for five minutes.
    relay_reopen_after_s: float = Field(default=180.0, ge=10, le=86_400)

    #: How often the worker looks for days that are over and have no statement.
    statements_every_s: float = Field(default=600.0, ge=10, le=86_400)

    http_port: int = Field(default=8080, ge=1024, le=65535)

    @field_validator("amqp_urls")
    @classmethod
    def _amqp_urls(cls, value: SecretStr) -> SecretStr:
        urls = [url.strip() for url in value.get_secret_value().split(",") if url.strip()]
        if not urls:
            raise ValueError("at least one amqp:// URL is required")
        for url in urls:
            parts = urlsplit(url)
            if parts.scheme not in {"amqp", "amqps"} or not parts.hostname:
                raise ValueError(f"not an amqp:// URL: {parts.scheme}://{parts.hostname or '?'}")
        return value

    def amqp_url_list(self) -> list[str]:
        return [url.strip() for url in self.amqp_urls.get_secret_value().split(",") if url.strip()]
