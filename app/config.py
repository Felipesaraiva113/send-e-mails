from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv is optional at runtime
    load_dotenv = None

DEFAULT_TIME_ZONE = "America/Sao_Paulo"
DEFAULT_API_BASE_URL = "https://api.resend.com"

_TRUE_VALUES = {"1", "true", "t", "yes", "y", "on"}


def _bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in _TRUE_VALUES


def _int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    return int(value)


def _float(value: str | None, default: float) -> float:
    if value is None or not value.strip():
        return default
    return float(value)


def _csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip().lower() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    database_url: str
    direct_database_url: str
    schema_owner: str
    email_api_key: str
    email_from: str
    email_reply_to: str | None
    email_api_base_url: str
    allowed_recipients: tuple[str, ...]
    test_email: str | None
    dry_run: bool
    time_zone: str
    max_attempts: int
    send_concurrency: int
    log_level: str
    http_timeout: float
    provider_max_retries: int
    retry_base_delay: float

    @classmethod
    def from_env(cls, load_file: bool = True) -> Settings:
        if load_file and load_dotenv is not None:
            load_dotenv(override=False)

        database_url = os.getenv("DATABASE_URL", "").strip()
        direct_database_url = os.getenv("DIRECT_DATABASE_URL", "").strip() or database_url
        if not database_url:
            raise ValueError("DATABASE_URL nao configurada")

        email_reply_to = os.getenv("EMAIL_REPLY_TO", "").strip() or None
        test_email = os.getenv("TEST_EMAIL", "").strip().lower() or None
        time_zone = (
            os.getenv("TIME_ZONE", "").strip()
            or os.getenv("TZ", "").strip()
            or DEFAULT_TIME_ZONE
        )

        settings = cls(
            database_url=database_url,
            direct_database_url=direct_database_url,
            schema_owner=os.getenv("DB_SCHEMA_OWNER", "email_worker").strip() or "email_worker",
            email_api_key=os.getenv("EMAIL_API_KEY", "").strip(),
            email_from=os.getenv("EMAIL_FROM", "").strip(),
            email_reply_to=email_reply_to,
            email_api_base_url=(
                os.getenv("EMAIL_API_BASE_URL", "").strip()
                or os.getenv("RESEND_BASE_URL", "").strip()
                or DEFAULT_API_BASE_URL
            ),
            allowed_recipients=_csv(os.getenv("ALLOWED_RECIPIENTS")),
            test_email=test_email,
            dry_run=_bool(os.getenv("DRY_RUN"), default=True),
            time_zone=time_zone,
            max_attempts=_int(os.getenv("MAX_ATTEMPTS"), 5),
            send_concurrency=_int(os.getenv("SEND_CONCURRENCY"), 5),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
            http_timeout=_float(os.getenv("HTTP_TIMEOUT"), 20.0),
            provider_max_retries=_int(os.getenv("PROVIDER_MAX_RETRIES"), 3),
            retry_base_delay=_float(os.getenv("RETRY_BASE_DELAY"), 1.0),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("MAX_ATTEMPTS deve ser >= 1")
        if self.send_concurrency < 1:
            raise ValueError("SEND_CONCURRENCY deve ser >= 1")
        if self.provider_max_retries < 0:
            raise ValueError("PROVIDER_MAX_RETRIES deve ser >= 0")
        if not self.dry_run:
            if not self.email_api_key:
                raise ValueError("EMAIL_API_KEY obrigatoria quando DRY_RUN=false")
            if not self.email_from:
                raise ValueError("EMAIL_FROM obrigatorio quando DRY_RUN=false")

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.time_zone)

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def today(self) -> date:
        return self.now().date()
