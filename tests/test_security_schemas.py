import pytest
from pydantic import ValidationError

from app.config import Settings
from app.schemas import SettingsIn
from app.security import Crypto, CryptoError


def test_crypto_roundtrip_and_wrong_key():
    c = Crypto("a-secret-key-of-sufficient-length")
    token = c.encrypt("hunter2")
    assert "hunter2" not in token and c.decrypt(token) == "hunter2"
    assert c.decrypt_json(c.encrypt_json({"a": [1, 2]})) == {"a": [1, 2]}
    with pytest.raises(CryptoError):
        Crypto("a-different-secret-key-value").decrypt(token)
    with pytest.raises(CryptoError):
        c.decrypt("garbage")


def test_settings_validation():
    ok = SettingsIn(provider="gemini", priority_contacts=[" Boss@Corp.com ", "@vip.org", ""], timezone="Europe/Paris",
                    hours_back=10, max_lookback_hours=20, augur_status_url="https://augur.example.com/x/tok/status.json")
    assert ok.priority_contacts == ["boss@corp.com", "@vip.org"]
    for bad in ({"provider": "bard"}, {"hours_back": 0}, {"max_emails": 1000}, {"timezone": "Mars/Base"},
                {"priority_contacts": ["not-an-address"]}, {"hours_back": 50, "max_lookback_hours": 10},
                {"local_triage_threshold": 0.1}, {"max_workers": 99}):
        with pytest.raises(ValidationError):
            SettingsIn(**bad)


@pytest.mark.parametrize("url", ["http://example.com/x", "https://localhost/x", "https://127.0.0.1/x",
                                 "https://10.0.0.5/x", "https://169.254.169.254/latest", "https://db.internal/x",
                                 "ftp://example.com"])
def test_augur_url_rejects_unsafe_targets(url):
    with pytest.raises(ValidationError):
        SettingsIn(augur_status_url=url)


def test_server_settings_helpers():
    s = Settings(secret_key="x" * 20, allowed_emails=" A@x.com, b@x.com ,", public_base_url="https://mail-agent.example.com/",
                 gemini_api_key="g")
    assert s.allowed_email_set == {"a@x.com", "b@x.com"} and s.cookie_secure
    assert s.redirect_uri == "https://mail-agent.example.com/auth/callback"
    assert s.server_api_key("gemini") == "g" and s.server_api_key("claude") == ""
    with pytest.raises(ValidationError):
        Settings(secret_key="short")
