from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from app.config import Settings
from app.db import init_db, make_engine, make_session_factory
from app.google import auth
from app.models import Run, User, UserSettings, utcnow
from app.services.runner import RunConflict, create_run, mark_interrupted
from app.services.scheduler import is_due, run_due

UTC = timezone.utc


@pytest.fixture
def sf():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


def add_user(s, tz="Europe/Bucharest", hour=7, enabled=True, connected=True, email="u@x.com"):
    u = User(email=email, timezone=tz, encrypted_credentials="enc" if connected else None)
    s.add(u)
    s.flush()
    s.add(UserSettings(user_id=u.id, briefing_hour=hour, schedule_enabled=enabled))
    s.commit()
    return u, s.get(UserSettings, u.id)


def test_is_due_respects_local_hour_and_catch_up_window(sf):
    with sf() as s:
        u, row = add_user(s)  # Bucharest = UTC+2 in December
        at = lambda h, m=0: datetime(2026, 12, 14, h, m, tzinfo=UTC)
        assert not is_due(s, u, row, at(4, 59))   # 06:59 local
        assert is_due(s, u, row, at(5, 0))        # 07:00 local
        assert is_due(s, u, row, at(7, 30))       # 09:30 local, still within catch-up
        assert not is_due(s, u, row, at(8, 0))    # 10:00 local, too late


def test_is_due_requires_enabled_and_connected(sf):
    with sf() as s:
        u1, r1 = add_user(s, enabled=False, email="a@x.com")
        u2, r2 = add_user(s, connected=False, email="b@x.com")
        now = datetime(2026, 12, 14, 5, 0, tzinfo=UTC)
        assert not is_due(s, u1, r1, now) and not is_due(s, u2, r2, now)


def test_is_due_only_once_per_local_day_but_retries_after_failure(sf):
    with sf() as s:
        u, row = add_user(s)
        now = datetime(2026, 12, 14, 5, 10, tzinfo=UTC)
        failed = Run(user_id=u.id, trigger="schedule", mode="full", status="failed", created_at=now)
        s.add(failed)
        s.commit()
        assert is_due(s, u, row, now + timedelta(hours=1))  # failed run does not count
        failed.status = "succeeded"
        s.commit()
        assert not is_due(s, u, row, now + timedelta(hours=1))
        assert is_due(s, u, row, now + timedelta(days=1))   # next day


def test_manual_runs_do_not_suppress_the_scheduled_briefing(sf):
    with sf() as s:
        u, row = add_user(s)
        now = datetime(2026, 12, 14, 5, 10, tzinfo=UTC)
        s.add(Run(user_id=u.id, trigger="manual", mode="full", status="succeeded", created_at=now))
        s.commit()
        assert is_due(s, u, row, now)


def test_run_due_executes_and_reports(sf):
    executed = []

    def execute(run_id):
        executed.append(run_id)
        with sf() as s:
            s.get(Run, run_id).status = "succeeded"
            s.commit()

    with sf() as s:
        add_user(s, tz="UTC", hour=7)
    assert run_due(sf, execute, datetime(2026, 12, 14, 6, 0, tzinfo=UTC)) == []
    out = run_due(sf, execute, datetime(2026, 12, 14, 7, 5, tzinfo=UTC))
    assert len(out) == 1 and out[0]["status"] == "succeeded" and executed == [out[0]["run_id"]]
    assert run_due(sf, execute, datetime(2026, 12, 14, 8, 5, tzinfo=UTC)) == []


def test_create_run_conflict_and_interrupted_recovery(sf):
    with sf() as s:
        u, _ = add_user(s)
        run = create_run(s, u, "full")
        s.commit()
        with pytest.raises(RunConflict):
            create_run(s, u, "full")
        assert run.status == "queued"
    assert mark_interrupted(sf) == 1
    with sf() as s:
        assert s.get(Run, 1).status == "failed" and "restart" in s.get(Run, 1).error_message
        create_run(s, s.get(User, 1), "test")  # no longer blocked


# ------------------------------------------------------------------ OAuth helper
def oauth_settings():
    return Settings(secret_key="x" * 20, google_client_id="cid.apps.googleusercontent.com", google_client_secret="sec",
                    public_base_url="http://localhost:8080")


def test_authorization_url_requests_offline_access_pkce_and_all_scopes():
    url, state, verifier = auth.authorization_url(oauth_settings())
    q = parse_qs(urlparse(url).query)
    assert urlparse(url).netloc == "accounts.google.com"
    assert q["client_id"] == ["cid.apps.googleusercontent.com"] and q["state"] == [state]
    assert q["redirect_uri"] == ["http://localhost:8080/auth/callback"]
    assert q["access_type"] == ["offline"] and q["prompt"] == ["consent"] and q["response_type"] == ["code"]
    assert q["code_challenge_method"] == ["S256"] and q["code_challenge"] and len(verifier) >= 43
    assert set(q["scope"][0].split()) == set(auth.SCOPES)
    assert q["include_granted_scopes"] == ["false"]


def test_authorization_requires_configuration():
    with pytest.raises(auth.AuthError, match="GOOGLE_CLIENT_ID"):
        auth.authorization_url(Settings(secret_key="x" * 20))


class FakeCreds:
    def __init__(self, scopes, refresh="rt"):
        self.scopes, self.refresh_token, self.token = scopes, refresh, "at"


class FakeFlow:
    creds = None

    def __init__(self):
        self.code_verifier = None

    def fetch_token(self, code):
        self.code = code

    @property
    def credentials(self):
        return FakeFlow.creds


def test_exchange_code_enforces_scopes_and_refresh_token(monkeypatch):
    monkeypatch.setattr(auth, "_flow", lambda settings, state=None: FakeFlow())
    FakeFlow.creds = FakeCreds(auth.SCOPES)
    assert auth.exchange_code(oauth_settings(), "c", "s", "v").refresh_token == "rt"
    FakeFlow.creds = FakeCreds([auth.EMAIL_SCOPE, auth.CALENDAR_SCOPE])  # user un-ticked Gmail
    with pytest.raises(auth.AuthError, match="Gmail and Calendar"):
        auth.exchange_code(oauth_settings(), "c", "s", "v")
    FakeFlow.creds = FakeCreds(auth.SCOPES, refresh=None)
    with pytest.raises(auth.AuthError, match="refresh token"):
        auth.exchange_code(oauth_settings(), "c", "s", "v")


def test_credentials_payload_roundtrip():
    creds = auth.credentials_from_payload(oauth_settings(), {"refresh_token": "rt", "scopes": ["a"]})
    assert creds.refresh_token == "rt" and creds.client_id.startswith("cid") and creds.token_uri == auth.TOKEN_URI
    assert auth.credentials_to_payload(FakeCreds(["a", "b"])) == {"refresh_token": "rt", "scopes": ["a", "b"]}
