"""Application configuration, loaded from environment variables / a ``.env`` file."""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Server-level settings. Per-user preferences live in the database."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_env: str = "development"
    secret_key: str = Field(min_length=16, description="Signs session cookies and encrypts stored secrets")
    database_url: str = "sqlite:///./data/aurora.db"
    public_base_url: str = "http://localhost:8080"

    # Google OAuth client (Web application type)
    google_client_id: str = ""
    google_client_secret: str = ""

    # Scheduling
    cron_secret: str = ""
    enable_internal_scheduler: bool = False
    default_timezone: str = "UTC"

    # Access control: comma separated e-mail addresses allowed to sign in (empty = any Google account)
    allowed_emails: str = ""

    # Optional server-side fallback LLM keys (users can also store their own keys)
    claude_api_key: str = ""
    openai_api_key: str = ""
    gemini_api_key: str = ""
    grok_api_key: str = ""

    @property
    def cookie_secure(self) -> bool:
        return self.public_base_url.lower().startswith("https://")

    @property
    def allowed_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_emails.split(",") if e.strip()}

    @property
    def redirect_uri(self) -> str:
        return self.public_base_url.rstrip("/") + "/auth/callback"

    def server_api_key(self, provider: str) -> str:
        return {
            "claude": self.claude_api_key,
            "openai": self.openai_api_key,
            "gemini": self.gemini_api_key,
            "grok": self.grok_api_key,
        }.get(provider, "")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
