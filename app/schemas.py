"""Pydantic schemas for the HTTP API."""
from __future__ import annotations

import ipaddress
import re
from typing import Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

from app.llm.providers import PROVIDERS

_EMAIL_OR_DOMAIN = re.compile(r"^(@[a-z0-9.\-]+\.[a-z]{2,}|[^@\s]+@[^@\s]+\.[^@\s]+)$", re.I)


def _check_public_https(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise ValueError("must be an https:// URL")
    if host == "localhost" or host.endswith((".local", ".internal")):
        raise ValueError("must not point to a local or internal host")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        raise ValueError("must not point to a private address")
    return url


class SettingsIn(BaseModel):
    """Everything is optional so the UI can send partial updates."""

    provider: Optional[str] = None
    model: Optional[str] = Field(default=None, max_length=128)
    api_key: Optional[str] = Field(default=None, max_length=512, description="Write-only; stored encrypted")
    clear_api_key: bool = False
    hours_back: Optional[int] = Field(default=None, ge=1, le=168)
    max_lookback_hours: Optional[int] = Field(default=None, ge=1, le=336)
    max_emails: Optional[int] = Field(default=None, ge=1, le=200)
    max_body_chars: Optional[int] = Field(default=None, ge=200, le=10000)
    sent_context_days: Optional[int] = Field(default=None, ge=0, le=30)
    sent_context_max: Optional[int] = Field(default=None, ge=0, le=100)
    briefing_hour: Optional[int] = Field(default=None, ge=0, le=23)
    persona_name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    priority_contacts: Optional[list[str]] = Field(default=None, max_length=100)
    gmail_search: Optional[str] = Field(default=None, max_length=512)
    augur_status_url: Optional[str] = Field(default=None, max_length=1024)
    timezone: Optional[str] = None
    schedule_enabled: Optional[bool] = None
    max_workers: Optional[int] = Field(default=None, ge=1, le=8)
    requests_per_minute: Optional[int] = Field(default=None, ge=1, le=1000)
    collect_training_data: Optional[bool] = None
    use_local_triage: Optional[bool] = None
    local_triage_threshold: Optional[float] = Field(default=None, ge=0.5, le=0.999)

    @field_validator("provider")
    @classmethod
    def _provider(cls, v):
        if v is not None and v not in PROVIDERS:
            raise ValueError(f"must be one of: {', '.join(PROVIDERS)}")
        return v

    @field_validator("priority_contacts")
    @classmethod
    def _contacts(cls, v):
        if v is None:
            return v
        cleaned = [c.strip().lower() for c in v if c and c.strip()]
        for c in cleaned:
            if not _EMAIL_OR_DOMAIN.match(c):
                raise ValueError(f"'{c}' is not an e-mail address or an @domain")
        return cleaned

    @field_validator("augur_status_url")
    @classmethod
    def _augur(cls, v):
        return _check_public_https(v.strip()) if v and v.strip() else v

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        if v is None:
            return v
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError("unknown time zone") from None
        return v

    @model_validator(mode="after")
    def _lookback(self):
        if self.hours_back and self.max_lookback_hours and self.max_lookback_hours < self.hours_back:
            raise ValueError("max_lookback_hours must be >= hours_back")
        return self


class RunIn(BaseModel):
    mode: str = Field(default="full", pattern="^(full|test|preview)$")
