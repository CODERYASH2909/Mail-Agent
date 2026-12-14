import httpx
import pytest

from app.briefing import augur
from app.briefing.render import COLORS, augur_headline, divider
from app.config import Settings
from app.google import auth
from app.models import User, UserSettings
from app.security import Crypto
from app.services import factory as factory_mod
from app.services.factory import ServiceFactory
from app.services.settings_service import ConfigError

URL = "https://augur.example.com/x/tok/status.json"


def http_returning(payload=None, status=200, exc=None):
    def handler(req):
        if exc:
            raise exc
        assert str(req.url) == URL
        return httpx.Response(status, json=payload) if payload is not None else httpx.Response(status, text="no")
    return httpx.Client(transport=httpx.MockTransport(handler))


def block(http):
    return augur.build_augur_section(URL, COLORS, augur_headline, divider(), http)


def test_unconfigured_augur_renders_nothing():
    assert augur.build_augur_section("", COLORS, augur_headline, divider()) == ""


def test_healthy_status_block():
    html = block(http_returning({"ok": True, "env": "prod", "alerts": [], "services": {"api": "active", "db": "active"},
                                 "forecast": {"available": True, "resources_active": 8, "resources_total": 10,
                                              "beating": 5, "behind": 2, "pending": 1, "last_submission": "2h ago"},
                                 "host": {"disk_used_pct": 41, "mem_used_pct": 63}}))
    for expected in ("HEALTHY", "PROD", "8/10 resources active", "5 beating", "last submit 2h ago",
                     "all services active", "disk 41%", "mem 63%"):
        assert expected in html, expected


def test_unhealthy_status_lists_alerts_and_bad_services_escaped():
    html = block(http_returning({"ok": False, "alerts": ["<b>disk full</b>", "backup late"],
                                 "services": {"api": "failed", "db": "active"}, "forecast": {"available": False}}))
    assert "2 ALERTS" in html and "&lt;b&gt;disk full&lt;/b&gt;" in html and "<b>disk" not in html
    assert "api (failed)" in html and "scorecard unavailable" in html


@pytest.mark.parametrize("client", [http_returning(status=500),
                                    http_returning(exc=httpx.ConnectError("down")),
                                    http_returning(payload=["not", "a", "dict"])])
def test_unreachable_augur_shows_one_line_warning_not_an_exception(client):
    assert "Status endpoint unreachable" in block(client)


# ------------------------------------------------------------------ Google helpers with mocked HTTP
def test_fetch_userinfo_and_revoke():
    seen = {}

    def handler(req):
        seen[req.url.path] = req
        if req.url.path.endswith("userinfo"):
            return httpx.Response(200, json={"email": "me@x.com", "sub": "1", "name": "Me"})
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert auth.fetch_userinfo("tok", client)["email"] == "me@x.com"
    assert seen["/v1/userinfo"].headers["authorization"] == "Bearer tok"
    assert auth.revoke("rt", client) is True and b"token=rt" in seen["/revoke"].content
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(auth.AuthError):
        auth.fetch_userinfo("tok", bad)
    assert auth.revoke("rt", bad) is False
    noemail = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"sub": "1"})))
    with pytest.raises(auth.AuthError, match="e-mail"):
        auth.fetch_userinfo("tok", noemail)


# ------------------------------------------------------------------ ServiceFactory wiring
@pytest.fixture
def parts():
    settings = Settings(secret_key="x" * 20, google_client_id="cid", google_client_secret="sec",
                        gemini_api_key="server-gemini-key")
    crypto = Crypto(settings.secret_key)
    user = User(id=1, email="me@x.com", timezone="Europe/Paris",
                encrypted_credentials=crypto.encrypt_json({"refresh_token": "rt", "scopes": ["s"]}))
    row = UserSettings(user_id=1, provider="gemini", model=None, max_body_chars=1234, requests_per_minute=None,
                       use_local_triage=False, priority_contacts=[])
    return settings, crypto, user, row


def test_factory_builds_real_clients_from_stored_credentials(parts, monkeypatch):
    settings, crypto, user, row = parts
    captured = {}
    monkeypatch.setattr(auth, "refresh", lambda creds: creds)
    monkeypatch.setattr(factory_mod.GmailService, "from_credentials",
                        classmethod(lambda cls, creds, email, tz, max_body: captured.update(
                            gmail=(creds.refresh_token, email, str(tz), max_body)) or "GMAIL"))
    monkeypatch.setattr(factory_mod.CalendarService, "from_credentials",
                        classmethod(lambda cls, creds, tz: captured.update(cal=str(tz)) or "CAL"))
    services = ServiceFactory(settings, crypto).build(None, user, row, "full")
    assert captured["gmail"] == ("rt", "me@x.com", "Europe/Paris", 1234) and captured["cal"] == "Europe/Paris"
    assert (services.mail, services.calendar, services.triage) == ("GMAIL", "CAL", None)
    assert services.llm.provider == "gemini" and services.llm.model == "gemini-2.5-flash"  # server fallback key used
    services.close()


def test_factory_reports_fixable_configuration_problems(parts, monkeypatch):
    settings, crypto, user, row = parts
    f = ServiceFactory(settings, crypto)
    user.encrypted_credentials = None
    with pytest.raises(ConfigError, match="not connected"):
        f.build(None, user, row, "full")
    user.encrypted_credentials = Crypto("another-secret-key-value").encrypt_json({"refresh_token": "x"})
    with pytest.raises(ConfigError, match="reconnect"):
        f.build(None, user, row, "full")
    user.encrypted_credentials = crypto.encrypt_json({"refresh_token": "rt"})

    def revoked(creds):
        raise auth.AuthError("Google access was revoked or expired. Please reconnect your Google account.")

    monkeypatch.setattr(auth, "refresh", revoked)
    with pytest.raises(ConfigError, match="revoked"):
        f.build(None, user, row, "full")
    monkeypatch.setattr(auth, "refresh", lambda c: c)
    row.provider = "claude"  # no personal key and no server key for claude
    with pytest.raises(ConfigError, match="No API key"):
        f.build(None, user, row, "full")
