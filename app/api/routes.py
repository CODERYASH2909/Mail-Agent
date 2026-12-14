"""JSON API (all routes require a signed-in user, except health and cron)."""
from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import csrf_guard, current_user, get_session
from app.ml.trainer import TrainingError
from app.models import Briefing, EmailAnalysisRow, Run, User
from app.schemas import RunIn, SettingsIn
from app.services import ml_service
from app.services.runner import RunConflict, create_run
from app.services.scheduler import run_due
from app.services.settings_service import ConfigError, apply_update, get_or_create, to_public

router = APIRouter()
secured = APIRouter(dependencies=[Depends(csrf_guard)])


def _run_summary(r: Run) -> dict:
    return {"id": r.id, "mode": r.mode, "trigger": r.trigger, "status": r.status, "provider": r.provider,
            "model": r.model, "window": r.window_label, "emails_fetched": r.emails_fetched,
            "emails_analyzed": r.emails_analyzed, "llm_calls": r.llm_calls, "local_skips": r.local_skips,
            "errors": r.error_count, "repair_rounds": r.repair_rounds, "error_message": r.error_message,
            "created_at": r.created_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None}


def _own_run(session: Session, user: User, run_id: int) -> Run:
    run = session.get(Run, run_id)
    if run is None or run.user_id != user.id:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@router.get("/healthz")
def healthz():
    return {"status": "ok"}


@router.get("/api/me")
def me(user: User = Depends(current_user), session: Session = Depends(get_session)):
    row = get_or_create(session, user)
    session.commit()
    return {"email": user.email, "name": user.name, "timezone": user.timezone,
            "last_run_epoch": user.last_run_epoch, "schedule_enabled": row.schedule_enabled}


@router.get("/api/settings")
def read_settings(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    row = get_or_create(session, user)
    session.commit()
    return to_public(user, row, request.app.state.crypto, request.app.state.settings)


@secured.put("/api/settings")
def update_settings(body: SettingsIn, request: Request, user: User = Depends(current_user),
                    session: Session = Depends(get_session)):
    row = get_or_create(session, user)
    try:
        apply_update(session, user, row, body, request.app.state.crypto)
    except ConfigError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    return to_public(user, row, request.app.state.crypto, request.app.state.settings)


@secured.post("/api/runs", status_code=202)
def start_run(body: RunIn, request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    try:
        run = create_run(session, user, body.mode, "manual")
    except RunConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    session.commit()
    request.app.state.launch_run(run.id)
    return {"run_id": run.id, "status": run.status}


@router.get("/api/runs")
def list_runs(limit: int = 30, user: User = Depends(current_user), session: Session = Depends(get_session)):
    runs = session.scalars(select(Run).where(Run.user_id == user.id).order_by(Run.id.desc()).limit(min(limit, 100)))
    return [_run_summary(r) for r in runs]


@router.get("/api/runs/{run_id}")
def run_detail(run_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    run = _own_run(session, user, run_id)
    rows = session.scalars(select(EmailAnalysisRow).where(EmailAnalysisRow.run_id == run.id).order_by(EmailAnalysisRow.id))
    briefing = run.briefing
    return {**_run_summary(run), "events": run.events,
            "overview": briefing.overview if briefing else "", "briefing_sent": bool(briefing and briefing.sent),
            "has_briefing": briefing is not None,
            "analyses": [{"thread_id": a.thread_id, "subject": a.subject, "sender": a.sender, "category": a.category,
                          "owner": a.owner, "summary": a.summary, "source": a.source, "error": a.error,
                          "confidence": a.confidence, "gmail_url": a.gmail_url} for a in rows]}


@router.get("/api/runs/{run_id}/briefing.html", response_class=HTMLResponse)
def briefing_html(run_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    run = _own_run(session, user, run_id)
    briefing: Optional[Briefing] = run.briefing
    if briefing is None:
        raise HTTPException(status_code=404, detail="No briefing for this run")
    html = briefing.html.replace("<head>", '<head><base target="_blank">', 1)
    # Sandboxed: no scripts, no forms, no same-origin access; links may open in a new tab.
    headers = {"Content-Security-Policy": "sandbox allow-popups allow-popups-to-escape-sandbox; default-src 'none'; "
                                          "style-src 'unsafe-inline'; img-src https: data:",
               "X-Frame-Options": "SAMEORIGIN", "Cache-Control": "no-store"}
    return HTMLResponse(html, headers=headers)


# ---------------------------------------------------------------- local PyTorch model
@router.get("/api/ml/status")
def ml_status(user: User = Depends(current_user), session: Session = Depends(get_session)):
    return ml_service.status(session, user.id, get_or_create(session, user))


@secured.post("/api/ml/train")
def ml_train(user: User = Depends(current_user), session: Session = Depends(get_session)):
    try:
        model, result = ml_service.train_for_user(session, user.id)
    except TrainingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    return {"model_id": model.id, "n_train": result.n_train, "n_val": result.n_val, "metrics": result.metrics,
            "auto_skip_safe": result.auto_skip_safe, "skip_threshold": result.skip_threshold}


@secured.delete("/api/ml/model")
def ml_delete(user: User = Depends(current_user), session: Session = Depends(get_session)):
    for m in session.scalars(select(ml_service.TriageModel).where(ml_service.TriageModel.user_id == user.id)):
        session.delete(m)
    session.commit()
    return {"ok": True}


# ---------------------------------------------------------------- account
@secured.delete("/api/account")
def delete_account(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    """Disconnect Google (best-effort revoke) and delete every stored record for this user."""
    revoked = False
    if user.encrypted_credentials:
        try:
            payload = request.app.state.crypto.decrypt_json(user.encrypted_credentials)
            revoked = bool(request.app.state.google.revoke(payload.get("refresh_token", "")))
        except Exception:
            revoked = False
    session.delete(user)
    session.commit()
    request.session.clear()
    return {"ok": True, "google_token_revoked": revoked}


# ---------------------------------------------------------------- cron (Cloud Scheduler)
@router.post("/api/cron/run-due")
def cron_run_due(request: Request, x_cron_secret: Optional[str] = Header(default=None)):
    expected = request.app.state.settings.cron_secret
    if not expected or not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(status_code=401, detail="Invalid cron secret")
    results = run_due(request.app.state.session_factory, request.app.state.execute_run)
    return {"ran": results}


router.include_router(secured)
