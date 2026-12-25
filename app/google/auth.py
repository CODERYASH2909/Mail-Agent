"""Google OAuth 2.0 (authorization-code flow with PKCE) and credential helpers."""
from __future__ import annotations

import os
from typing import Optional

import httpx
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from app.config import Settings

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
SCOPES = ["openid", EMAIL_SCOPE, GMAIL_SCOPE, CALENDAR_SCOPE]
REQUIRED_SCOPES = {EMAIL_SCOPE, GMAIL_SCOPE, CALENDAR_SCOPE}
TOKEN_URI = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"


class AuthError(Exception):
    """User-facing authentication/authorisation failure."""


def _prepare_environment(settings: Settings) -> None:
    # Google may return the scopes in a different order / with extras; do not fail on that.
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    # oauthlib refuses plain http redirect URIs unless told otherwise; only allow for local development.
    base = settings.public_base_url.lower()
    if base.startswith("http://localhost") or base.startswith("http://127.0.0.1"):
        os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")


def _flow(settings: Settings, state: Optional[str] = None) -> Flow:
    if not settings.google_client_id or not settings.google_client_secret:
        raise AuthError("Google OAuth is not configured (set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET).")
    _prepare_environment(settings)
    config = {
        "web": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": TOKEN_URI,
            "redirect_uris": [settings.redirect_uri],
        }
    }
    return Flow.from_client_config(config, scopes=SCOPES, redirect_uri=settings.redirect_uri, state=state)


def authorization_url(settings: Settings) -> tuple[str, str, str]:
    """Returns ``(url, state, code_verifier)``. State and verifier must be kept for the callback."""
    flow = _flow(settings)
    url, state = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="false")
    return url, state, flow.code_verifier or ""


def exchange_code(settings: Settings, code: str, state: str, code_verifier: str) -> Credentials:
    flow = _flow(settings, state=state)
    flow.code_verifier = code_verifier or None
    flow.fetch_token(code=code)
    creds = flow.credentials
    granted = set(creds.scopes or [])
    missing = REQUIRED_SCOPES - granted
    if missing:
        raise AuthError("Mail Agent needs access to Gmail and Calendar. Please grant every requested permission.")
    if not creds.refresh_token:
        raise AuthError("Google did not return a refresh token. Remove Mail Agent from your Google account "
                        "permissions and connect again.")
    return creds


def credentials_to_payload(creds: Credentials) -> dict:
    return {"refresh_token": creds.refresh_token, "scopes": list(creds.scopes or [])}


def credentials_from_payload(settings: Settings, payload: dict) -> Credentials:
    return Credentials(
        token=None,
        refresh_token=payload["refresh_token"],
        token_uri=TOKEN_URI,
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        scopes=payload.get("scopes") or SCOPES,
    )


def refresh(creds: Credentials) -> Credentials:
    """Fetch a fresh access token now, so a revoked grant fails early with a clear message."""
    from google.auth.exceptions import RefreshError

    try:
        creds.refresh(GoogleRequest())
    except RefreshError as exc:
        raise AuthError("Google access was revoked or expired. Please reconnect your Google account.") from exc
    return creds


def fetch_userinfo(access_token: str, http: Optional[httpx.Client] = None) -> dict:
    client = http or httpx.Client(timeout=20)
    try:
        resp = client.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
    finally:
        if http is None:
            client.close()
    if resp.status_code != 200:
        raise AuthError("Could not read your Google profile.")
    data = resp.json()
    if not data.get("email"):
        raise AuthError("Google did not return an e-mail address.")
    return data


def revoke(token: str, http: Optional[httpx.Client] = None) -> bool:
    """Best-effort token revocation. Returns True on success."""
    client = http or httpx.Client(timeout=20)
    try:
        return client.post(REVOKE_URL, data={"token": token}).status_code == 200
    except httpx.HTTPError:
        return False
    finally:
        if http is None:
            client.close()


class GoogleAuth:
    """High-level OAuth helper used by the API (an injectable seam for tests)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def authorization_url(self) -> tuple[str, str, str]:
        return authorization_url(self.settings)

    def complete(self, code: str, state: str, code_verifier: str) -> tuple[dict, dict, Optional[str]]:
        """Exchange the code. Returns ``(profile, credential_payload, calendar_timezone)``."""
        from zoneinfo import ZoneInfo

        from app.google.calendar import CalendarService

        creds = exchange_code(self.settings, code, state, code_verifier)
        profile = fetch_userinfo(creds.token)
        tz_name = CalendarService.from_credentials(creds, ZoneInfo("UTC")).account_timezone()
        return profile, credentials_to_payload(creds), tz_name

    def revoke(self, refresh_token: str) -> bool:
        return revoke(refresh_token)
