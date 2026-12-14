"""Google sign-in (OAuth 2.0 authorization-code flow with PKCE)."""
from __future__ import annotations

import secrets
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import csrf_guard, get_session
from app.google.auth import AuthError
from app.models import User
from app.services.settings_service import get_or_create

router = APIRouter()


@router.get("/auth/login")
def login(request: Request):
    try:
        url, state, verifier = request.app.state.google.authorization_url()
    except AuthError as exc:
        return RedirectResponse(f"/?error={quote(str(exc))}", status_code=302)
    request.session["oauth_state"], request.session["oauth_verifier"] = state, verifier
    return RedirectResponse(url, status_code=302)


@router.get("/auth/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "",
             session: Session = Depends(get_session)):
    expected = request.session.pop("oauth_state", None)
    verifier = request.session.pop("oauth_verifier", "")
    if error:
        return RedirectResponse(f"/?error={quote('Google sign-in was cancelled: ' + error)}", status_code=302)
    if not code or not expected or not secrets.compare_digest(state, expected):
        return JSONResponse({"detail": "Invalid OAuth state. Start again from the home page."}, status_code=400)
    app = request.app
    try:
        profile, payload, tz_name = app.state.google.complete(code, state, verifier)
    except AuthError as exc:
        return RedirectResponse(f"/?error={quote(str(exc))}", status_code=302)
    except Exception:
        return RedirectResponse(f"/?error={quote('Google sign-in failed. Please try again.')}", status_code=302)

    email = profile["email"].lower()
    allowed = app.state.settings.allowed_email_set
    if allowed and email not in allowed:
        return RedirectResponse(f"/?error={quote('This account is not allowed to use this deployment.')}", status_code=302)

    user = session.scalars(select(User).where(User.email == email)).first()
    if user is None:
        tz = tz_name or app.state.settings.default_timezone
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            tz = "UTC"
        user = User(email=email, timezone=tz)
        session.add(user)
        session.flush()
    user.name = profile.get("name") or user.name
    user.google_sub = profile.get("sub") or user.google_sub
    user.encrypted_credentials = app.state.crypto.encrypt_json(payload)
    get_or_create(session, user)
    session.commit()
    request.session.clear()
    request.session["user_id"] = user.id
    return RedirectResponse("/", status_code=302)


@router.post("/auth/logout", dependencies=[Depends(csrf_guard)])
def logout(request: Request):
    request.session.clear()
    return {"ok": True}
