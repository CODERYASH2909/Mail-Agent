"""Builds the real collaborators (Gmail, Calendar, LLM, local model) for one run.

Tests substitute a different factory; the graph only depends on the interfaces in ``app.ports``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.config import Settings
from app.google import auth as gauth
from app.google.calendar import CalendarService
from app.google.gmail import GmailService
from app.llm.client import LLMClient
from app.models import User, UserSettings
from app.ports import CalendarPort, MailPort, TriagePort
from app.security import Crypto, CryptoError
from app.services import ml_service
from app.services.settings_service import ConfigError, resolve_api_key


@dataclass
class RunServices:
    mail: MailPort
    calendar: CalendarPort
    llm: LLMClient
    triage: Optional[TriagePort] = None

    def close(self) -> None:
        self.llm.close()


class ServiceFactory:
    def __init__(self, settings: Settings, crypto: Crypto) -> None:
        self.settings = settings
        self.crypto = crypto

    def build(self, session: Session, user: User, row: UserSettings, mode: str) -> RunServices:
        if not user.encrypted_credentials:
            raise ConfigError("Google account is not connected.")
        try:
            payload = self.crypto.decrypt_json(user.encrypted_credentials)
        except CryptoError as exc:
            raise ConfigError("Stored Google credentials cannot be read; please reconnect your account.") from exc
        try:
            creds = gauth.refresh(gauth.credentials_from_payload(self.settings, payload))
        except gauth.AuthError as exc:
            raise ConfigError(str(exc)) from exc
        tz = ZoneInfo(user.timezone or "UTC")
        api_key = resolve_api_key(row, self.crypto, self.settings)
        llm = LLMClient(row.provider, api_key, row.model, rpm=row.requests_per_minute)
        return RunServices(
            mail=GmailService.from_credentials(creds, user.email, tz, row.max_body_chars),
            calendar=CalendarService.from_credentials(creds, tz),
            llm=llm,
            triage=ml_service.load_triage(session, user, row),
        )
