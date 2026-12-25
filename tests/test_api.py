"""HTTP-level integration tests. Google and the mailbox are replaced by in-memory doubles; everything else
(FastAPI, SQLAlchemy, LangGraph, the runner, encryption, the PyTorch triage model) is the real implementation."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.google.auth import AuthError
from app.main import create_app
from app.models import Briefing, EmailAnalysisRow, Run, TriageModel, User, UserSettings
from app.services import ml_service
from app.services.factory import RunServices
from tests.helpers import FakeCalendar, FakeMail, analysis_json, make_email
from tests.test_agents_graph import ANSWERS, four_emails, scripted
from tests.test_ml import SKIP_WORDS, synth

H = {"X-Requested-With": "aurora"}


class FakeGoogle:
    def __init__(self):
        self.profile = {"email": "me@example.com", "name": "Me", "sub": "123"}
        self.revoked: list[str] = []
        self.fail: str | None = None

    def authorization_url(self):
        return "https://accounts.google.com/o/oauth2/auth?client_id=cid&state=STATE1", "STATE1", "verifier1"

    def complete(self, code, state, verifier):
        assert verifier == "verifier1"
        if self.fail:
            raise AuthError(self.fail)
        return self.profile, {"refresh_token": "rt-secret", "scopes": ["x"]}, "Europe/Bucharest"

    def revoke(self, token):
        self.revoked.append(token)
        return True


class FakeFactory:
    """Supplies a fake mailbox and a scripted (wire-level mocked) LLM; uses the real local-triage loader."""

    def __init__(self):
        self.mail = FakeMail(four_emails())
        self.llm_factory = lambda: scripted(ANSWERS)
        self.builds = 0

    def build(self, session, user, row, mode):
        from app.services.settings_service import resolve_api_key
        self.builds += 1
        self.mail.user_email = user.email
        resolve_api_key(row, self.crypto, self.settings)  # raises ConfigError when no key (same as production)
        return RunServices(self.mail, FakeCalendar(), self.llm_factory(), ml_service.load_triage(session, user, row))


@pytest.fixture
def env(tmp_path):
    settings = Settings(secret_key="test-secret-key-0123456789", database_url=f"sqlite:///{tmp_path}/t.db",
                        google_client_id="cid", google_client_secret="sec", cron_secret="cron-secret",
                        public_base_url="http://localhost:8080")
    factory, google = FakeFactory(), FakeGoogle()
    app = create_app(settings, service_factory=factory, google=google,
                      launch_run=lambda run_id: app.state.execute_run(run_id))
    factory.crypto, factory.settings = app.state.crypto, settings
    with TestClient(app) as client:
        client.factory, client.google, client.app_ref = factory, google, app
        yield client


def login(client, email="me@example.com"):
    client.google.profile = {"email": email, "name": "Me", "sub": "1"}
    r = client.get("/auth/login", follow_redirects=False)
    assert r.status_code == 302
    r = client.get("/auth/callback?code=abc&state=STATE1", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"


def set_key(client, key="sk-live-123", provider="claude"):
    r = client.put("/api/settings", json={"provider": provider, "api_key": key}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def db(client):
    return client.app_ref.state.session_factory()


# ------------------------------------------------------------------ basics and auth
def test_health_index_static_and_security_headers(env):
    assert env.get("/healthz").json() == {"status": "ok"}
    r = env.get("/")
    assert r.status_code == 200 and "<title>Mail Agent" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"] and r.headers["x-frame-options"] == "DENY"
    assert env.get("/static/app.js").status_code == 200 and env.get("/static/style.css").status_code == 200


def test_api_requires_login(env):
    for path in ("/api/me", "/api/settings", "/api/runs", "/api/ml/status", "/api/runs/1"):
        assert env.get(path).status_code == 401, path
    assert env.post("/api/runs", json={}, headers=H).status_code == 401


def test_login_redirects_to_google_and_stores_state(env):
    r = env.get("/auth/login", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://accounts.google.com/")


def test_callback_rejects_bad_state_and_missing_session(env):
    assert env.get("/auth/callback?code=abc&state=STATE1", follow_redirects=False).status_code == 400  # no login first
    env.get("/auth/login", follow_redirects=False)
    assert env.get("/auth/callback?code=abc&state=WRONG", follow_redirects=False).status_code == 400
    assert env.get("/api/me").status_code == 401


def test_callback_handles_google_errors(env):
    env.get("/auth/login", follow_redirects=False)
    r = env.get("/auth/callback?error=access_denied", follow_redirects=False)
    assert r.status_code == 302 and "error=" in r.headers["location"]
    env.get("/auth/login", follow_redirects=False)
    env.google.fail = "Mail Agent needs access to Gmail and Calendar."
    r = env.get("/auth/callback?code=abc&state=STATE1", follow_redirects=False)
    assert "Gmail" in r.headers["location"].replace("%20", " ")


def test_login_creates_user_with_timezone_and_encrypted_credentials(env):
    login(env)
    me = env.get("/api/me").json()
    assert me["email"] == "me@example.com" and me["timezone"] == "Europe/Bucharest"
    with db(env) as s:
        user = s.scalars(select(User)).one()
        assert "rt-secret" not in user.encrypted_credentials  # refresh token is encrypted at rest
        assert env.app_ref.state.crypto.decrypt_json(user.encrypted_credentials)["refresh_token"] == "rt-secret"
        assert s.get(UserSettings, user.id) is not None


def test_allowed_emails_restriction(tmp_path):
    settings = Settings(secret_key="test-secret-key-0123456789", database_url=f"sqlite:///{tmp_path}/a.db",
                        google_client_id="c", google_client_secret="s", allowed_emails="boss@corp.com")
    app = create_app(settings, google=FakeGoogle())
    with TestClient(app) as client:
        client.get("/auth/login", follow_redirects=False)
        r = client.get("/auth/callback?code=abc&state=STATE1", follow_redirects=False)
        assert "not%20allowed" in r.headers["location"] and client.get("/api/me").status_code == 401


def test_missing_oauth_configuration_is_reported_not_crashed(tmp_path):
    settings = Settings(secret_key="test-secret-key-0123456789", database_url=f"sqlite:///{tmp_path}/b.db")
    with TestClient(create_app(settings)) as client:
        r = client.get("/auth/login", follow_redirects=False)
        assert r.status_code == 302 and "GOOGLE_CLIENT_ID" in r.headers["location"].replace("%20", " ")


def test_csrf_header_required_for_state_changing_requests(env):
    login(env)
    assert env.put("/api/settings", json={"persona_name": "X"}).status_code == 403
    assert env.post("/api/runs", json={"mode": "preview"}).status_code == 403
    assert env.delete("/api/account").status_code == 403
    assert env.post("/auth/logout").status_code == 403
    assert env.post("/auth/logout", headers=H).status_code == 200 and env.get("/api/me").status_code == 401


# ------------------------------------------------------------------ settings
def test_settings_defaults_roundtrip_and_key_secrecy(env):
    login(env)
    s = env.get("/api/settings").json()
    assert s["provider"] == "gemini" and s["max_emails"] == 40 and s["hours_back"] == 20 and not s["has_key"]["claude"]
    out = set_key(env, "sk-live-123", "claude")
    assert out["has_key"]["claude"] and "sk-live-123" not in str(out) and "api_key" not in out
    with db(env) as s:
        row = s.scalars(select(UserSettings)).one()
        assert "sk-live-123" not in row.encrypted_api_keys
    r = env.put("/api/settings", json={"persona_name": "Dawn", "priority_contacts": ["Boss@Corp.com"], "max_emails": 10,
                                       "augur_status_url": "https://augur.example.com/x/t/status.json"}, headers=H)
    body = r.json()
    assert (body["persona_name"], body["priority_contacts"], body["max_emails"]) == ("Dawn", ["boss@corp.com"], 10)
    assert body["augur_status_url"].startswith("https://augur") and body["has_key"]["claude"]  # key survives other edits
    cleared = env.put("/api/settings", json={"provider": "claude", "clear_api_key": True}, headers=H).json()
    assert not cleared["has_key"]["claude"]


def test_settings_validation_errors(env):
    login(env)
    for bad in ({"provider": "bard"}, {"max_emails": 0}, {"timezone": "Nowhere/Land"},
                {"hours_back": 100, "max_lookback_hours": 50}, {"augur_status_url": "http://insecure.example.com"}):
        assert env.put("/api/settings", json=bad, headers=H).status_code == 422, bad
    env.put("/api/settings", json={"hours_back": 10, "max_lookback_hours": 40}, headers=H)
    assert env.put("/api/settings", json={"hours_back": 60}, headers=H).status_code == 422  # conflicts with stored max
    assert env.get("/api/settings").json()["hours_back"] == 10  # rolled back


# ------------------------------------------------------------------ runs
def run_and_get(env, mode="full"):
    r = env.post("/api/runs", json={"mode": mode}, headers=H)
    assert r.status_code == 202, r.text
    return env.get(f"/api/runs/{r.json()['run_id']}").json()


def test_full_run_persists_results_and_advances_watermark(env):
    login(env)
    set_key(env)
    run = run_and_get(env)
    assert run["status"] == "succeeded", run
    assert run["emails_fetched"] == 4 and run["llm_calls"] == 5 and run["errors"] == 0 and run["briefing_sent"]
    assert {a["subject"]: a["category"] for a in run["analyses"]} == {
        "Proposal": "action", "Contract": "action", "Deposit": "fyi", "Weekly digest": "skip"}
    assert [e["text"].split(":")[0] for e in run["events"]][:3] == ["started (full mode, claude)", "collector", "triage"]
    assert len(env.factory.mail.sent_briefings) == 1
    assert env.get("/api/me").json()["last_run_epoch"] is not None
    assert env.get("/api/runs").json()[0]["id"] == run["id"]

    # the next run starts from the watermark
    first_query = env.factory.mail.queries[0][0]
    run_and_get(env)
    second_query = [q for q, _ in env.factory.mail.queries if q.startswith("after:")][-1]
    assert first_query != second_query and "in:inbox" in second_query


def test_briefing_endpoint_is_sandboxed_html(env):
    login(env)
    set_key(env)
    run = run_and_get(env)
    r = env.get(f"/api/runs/{run['id']}/briefing.html")
    assert r.status_code == 200 and "Requires Your Attention" in r.text and '<base target="_blank">' in r.text
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox") and "default-src 'none'" in csp and "script-src" not in csp
    assert env.get("/api/runs/9999/briefing.html").status_code == 404


def test_preview_and_test_modes_do_not_move_the_watermark(env):
    login(env)
    set_key(env)
    preview = run_and_get(env, "preview")
    assert preview["status"] == "succeeded" and not preview["briefing_sent"] and env.factory.mail.sent_briefings == []
    assert env.get("/api/me").json()["last_run_epoch"] is None
    test = run_and_get(env, "test")
    assert test["briefing_sent"] and env.get("/api/me").json()["last_run_epoch"] is None


def test_run_without_api_key_fails_with_actionable_message(env):
    login(env)
    run = run_and_get(env)
    assert run["status"] == "failed" and "No API key" in run["error_message"]
    assert env.get("/api/me").json()["last_run_epoch"] is None


def test_send_failure_marks_run_failed_and_keeps_watermark(env):
    login(env)
    set_key(env)
    env.factory.mail.fail_send = True
    run = run_and_get(env)
    assert run["status"] == "failed" and "send failed" in run["error_message"]
    assert env.get("/api/me").json()["last_run_epoch"] is None and not run["has_briefing"]
    env.factory.mail.fail_send = False
    assert run_and_get(env)["status"] == "succeeded"  # a failed run does not block the next one


def test_concurrent_run_is_rejected(env):
    login(env)
    set_key(env)
    with db(env) as s:
        user = s.scalars(select(User)).one()
        s.add(Run(user_id=user.id, status="running", mode="full"))
        s.commit()
    assert env.post("/api/runs", json={"mode": "full"}, headers=H).status_code == 409


def test_stale_running_runs_are_recovered(env):
    from datetime import timedelta
    login(env)
    set_key(env)
    with db(env) as s:
        user = s.scalars(select(User)).one()
        s.add(Run(user_id=user.id, status="running", mode="full",
                  created_at=datetime.now(timezone.utc) - timedelta(hours=5)))
        s.commit()
    assert run_and_get(env)["status"] == "succeeded"


def test_invalid_run_mode_rejected(env):
    login(env)
    assert env.post("/api/runs", json={"mode": "evil"}, headers=H).status_code == 422


def test_users_cannot_see_each_others_runs(env):
    login(env, "alice@example.com")
    set_key(env)
    alice_run = run_and_get(env)
    env.post("/auth/logout", headers=H)
    login(env, "bob@example.com")
    assert env.get(f"/api/runs/{alice_run['id']}").status_code == 404
    assert env.get(f"/api/runs/{alice_run['id']}/briefing.html").status_code == 404
    assert env.get("/api/runs").json() == []
    assert env.get("/api/settings").json()["has_key"]["claude"] is False


# ------------------------------------------------------------------ training data + local model
def test_training_features_are_stored_only_when_opted_in(env):
    login(env)
    set_key(env)
    run_and_get(env)
    with db(env) as s:
        assert all(r.feature_text is None for r in s.scalars(select(EmailAnalysisRow)))
    env.put("/api/settings", json={"collect_training_data": True}, headers=H)
    run_and_get(env)
    with db(env) as s:
        rows = list(s.scalars(select(EmailAnalysisRow).where(EmailAnalysisRow.feature_text.is_not(None))))
        assert len(rows) == 4 and all("sd:" in r.feature_text and "Send proposal" not in r.feature_text for r in rows)


def seed_training_rows(client, n_per_class=120):
    with db(client) as s:
        user = s.scalars(select(User)).one()
        run = Run(user_id=user.id, status="succeeded", mode="full")
        s.add(run)
        s.flush()
        for i, ex in enumerate(synth(n_per_class)):
            s.add(EmailAnalysisRow(run_id=run.id, thread_id=f"s{i}", category=ex.label, feature_text=ex.feature_text))
        s.commit()


def test_ml_status_train_and_delete_flow(env):
    login(env)
    st = env.get("/api/ml/status").json()
    assert st["examples"] == 0 and st["model"] is None and st["min_examples"] == 150
    assert env.post("/api/ml/train", headers=H).status_code == 422  # not enough data yet
    seed_training_rows(env)
    res = env.post("/api/ml/train", headers=H)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["auto_skip_safe"] and body["metrics"]["accuracy"] >= 0.95
    st = env.get("/api/ml/status").json()
    assert st["examples"] >= 300 and st["model"]["auto_skip_safe"]
    with db(env) as s:
        assert s.scalars(select(TriageModel)).one().checkpoint[:2] == b"PK"  # torch zip archive stored in the DB
    assert env.delete("/api/ml/model", headers=H).json() == {"ok": True}
    assert env.get("/api/ml/status").json()["model"] is None


def test_runs_use_the_trained_model_to_skip_newsletters(env):
    login(env)
    set_key(env)
    seed_training_rows(env)
    assert env.post("/api/ml/train", headers=H).status_code == 200
    spam = make_email(7, subject="Weekly newsletter: big sale", body=" ".join(SKIP_WORDS * 2), unsub=True,
                      sender_email="deals@mail.promo.com")
    answers = {**ANSWERS, spam.subject: analysis_json("skip", skipReason="newsletter", summary="Promo.")}
    env.factory.llm_factory = lambda: scripted(answers)
    env.factory.mail.emails = [spam] + four_emails()[:3]
    before = run_and_get(env)  # model not enabled yet -> the LLM sees every email
    assert before["local_skips"] == 0
    env.put("/api/settings", json={"use_local_triage": True, "local_triage_threshold": 0.8}, headers=H)
    env.factory.mail.emails = [spam] + four_emails()[:3]
    run = run_and_get(env)
    assert run["status"] == "succeeded" and run["local_skips"] == 1
    local = [a for a in run["analyses"] if a["source"] == "local_model"]
    assert len(local) == 1 and local[0]["subject"] == "Weekly newsletter: big sale" and local[0]["confidence"] > 0.8
    assert run["llm_calls"] == before["llm_calls"] - 1  # one API call saved


# ------------------------------------------------------------------ account + cron
def test_account_deletion_removes_everything_and_revokes_google_access(env):
    login(env)
    set_key(env)
    run_and_get(env)
    out = env.delete("/api/account", headers=H).json()
    assert out == {"ok": True, "google_token_revoked": True} and env.google.revoked == ["rt-secret"]
    with db(env) as s:
        for model in (User, UserSettings, Run, EmailAnalysisRow, Briefing):
            assert s.scalars(select(model)).first() is None, model
    assert env.get("/api/me").status_code == 401


def test_cron_requires_secret(env):
    assert env.post("/api/cron/run-due").status_code == 401
    assert env.post("/api/cron/run-due", headers={"X-Cron-Secret": "nope"}).status_code == 401
    assert env.post("/api/cron/run-due", headers={"X-Cron-Secret": "cron-secret"}).json() == {"ran": []}


def test_cron_runs_due_users_once_per_day(env):
    login(env)
    set_key(env)
    hour = datetime.now(timezone.utc).hour
    env.put("/api/settings", json={"timezone": "UTC", "briefing_hour": hour, "schedule_enabled": True}, headers=H)
    h = {"X-Cron-Secret": "cron-secret"}
    first = env.post("/api/cron/run-due", headers=h).json()["ran"]
    assert len(first) == 1 and first[0]["status"] == "succeeded"
    assert len(env.factory.mail.sent_briefings) == 1
    assert env.post("/api/cron/run-due", headers=h).json() == {"ran": []}  # already done today
    assert env.get("/api/runs").json()[0]["trigger"] == "schedule"


def test_cron_is_disabled_without_a_configured_secret(tmp_path):
    settings = Settings(secret_key="test-secret-key-0123456789", database_url=f"sqlite:///{tmp_path}/c.db")
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/cron/run-due", headers={"X-Cron-Secret": ""}).status_code == 401
