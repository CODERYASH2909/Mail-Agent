"""Reading, updating and resolving per-user settings."""
from __future__ import annotations

from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.agents.graph import RunSettings
from app.config import Settings
from app.llm.providers import PROVIDERS, default_model
from app.models import User, UserSettings
from app.schemas import SettingsIn
from app.security import Crypto, CryptoError


class ConfigError(Exception):
    """A configuration problem the user can fix (shown verbatim in the UI)."""


def get_or_create(session: Session, user: User) -> UserSettings:
    row = session.get(UserSettings, user.id)
    if row is None:
        row = UserSettings(user_id=user.id)
        session.add(row)
        session.flush()
    return row


def _keys(row: UserSettings, crypto: Crypto) -> dict[str, str]:
    if not row.encrypted_api_keys:
        return {}
    try:
        return crypto.decrypt_json(row.encrypted_api_keys)
    except CryptoError:
        return {}


def apply_update(session: Session, user: User, row: UserSettings, data: SettingsIn, crypto: Crypto) -> None:
    fields = data.model_dump(exclude_unset=True)
    provider = fields.pop("provider", None) or row.provider
    api_key = fields.pop("api_key", None)
    clear = fields.pop("clear_api_key", False)
    augur = fields.pop("augur_status_url", None) if "augur_status_url" in fields else "__unset__"
    tz = fields.pop("timezone", None)

    row.provider = provider
    if api_key is not None or clear:
        keys = _keys(row, crypto)
        if clear:
            keys.pop(provider, None)
        if api_key and api_key.strip():
            keys[provider] = api_key.strip()
        row.encrypted_api_keys = crypto.encrypt_json(keys) if keys else None
    if augur != "__unset__":
        row.encrypted_augur_url = crypto.encrypt(augur) if augur else None
    if tz:
        user.timezone = tz
    for name, value in fields.items():
        if name == "model":
            value = value.strip() or None if value else None
        if name == "gmail_search":
            value = value.strip() or None if value else None
        setattr(row, name, value)
    if row.max_lookback_hours < row.hours_back:
        raise ConfigError("max_lookback_hours must be >= hours_back")


def to_public(user: User, row: UserSettings, crypto: Crypto, app_settings: Settings) -> dict:
    keys = _keys(row, crypto)
    augur = ""
    if row.encrypted_augur_url:
        try:
            augur = crypto.decrypt(row.encrypted_augur_url)
        except CryptoError:
            augur = ""
    return {
        "provider": row.provider, "model": row.model or "", "default_model": default_model(row.provider),
        "providers": list(PROVIDERS),
        "has_key": {p: bool(keys.get(p)) for p in PROVIDERS},
        "server_key_available": {p: bool(app_settings.server_api_key(p)) for p in PROVIDERS},
        "hours_back": row.hours_back, "max_lookback_hours": row.max_lookback_hours, "max_emails": row.max_emails,
        "max_body_chars": row.max_body_chars, "sent_context_days": row.sent_context_days,
        "sent_context_max": row.sent_context_max, "briefing_hour": row.briefing_hour,
        "persona_name": row.persona_name, "priority_contacts": list(row.priority_contacts or []),
        "gmail_search": row.gmail_search or "", "augur_status_url": augur, "timezone": user.timezone,
        "schedule_enabled": row.schedule_enabled, "max_workers": row.max_workers,
        "requests_per_minute": row.requests_per_minute, "collect_training_data": row.collect_training_data,
        "use_local_triage": row.use_local_triage, "local_triage_threshold": row.local_triage_threshold,
    }


def resolve_api_key(row: UserSettings, crypto: Crypto, app_settings: Settings) -> str:
    key = _keys(row, crypto).get(row.provider) or app_settings.server_api_key(row.provider)
    if not key:
        raise ConfigError(f"No API key for provider '{row.provider}'. Add one in Settings.")
    return key


def to_run_settings(user: User, row: UserSettings, crypto: Crypto, mode: str) -> RunSettings:
    augur = ""
    if row.encrypted_augur_url:
        try:
            augur = crypto.decrypt(row.encrypted_augur_url)
        except CryptoError:
            augur = ""
    return RunSettings(
        mode=mode, persona=row.persona_name, provider=row.provider, tz=ZoneInfo(user.timezone or "UTC"),
        hours_back=row.hours_back, max_lookback_hours=row.max_lookback_hours, max_emails=row.max_emails,
        sent_context_days=row.sent_context_days, sent_context_max=row.sent_context_max,
        priority_contacts=list(row.priority_contacts or []), gmail_search=row.gmail_search,
        max_workers=row.max_workers, augur_status_url=augur, last_run_epoch=user.last_run_epoch,
    )
