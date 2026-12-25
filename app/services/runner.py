"""Creates and executes briefing runs, persisting progress, results and the watermark."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agents.graph import GraphDeps, build_graph
from app.config import Settings
from app.llm.providers import default_model
from app.ml.features import build_feature_text
from app.models import Briefing, EmailAnalysisRow, Run, User, utcnow
from app.security import Crypto
from app.services.factory import ServiceFactory
from app.services.settings_service import ConfigError, get_or_create, to_run_settings
from app.utils import truncate

log = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
STALE_AFTER = timedelta(hours=2)


class RunConflict(Exception):
    """A run for this user is already in progress."""


def create_run(session: Session, user: User, mode: str, trigger: str = "manual",
               now: Optional[datetime] = None) -> Run:
    now = now or utcnow()
    cutoff = now - STALE_AFTER
    for r in session.scalars(select(Run).where(Run.user_id == user.id, Run.status.in_(ACTIVE))):
        created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)
        if created > cutoff:
            raise RunConflict("A briefing run is already in progress.")
        r.status, r.error_message, r.finished_at = "failed", "Run was interrupted.", utcnow()
    row = get_or_create(session, user)
    run = Run(user_id=user.id, mode=mode, trigger=trigger, status="queued", provider=row.provider,
              model=row.model or default_model(row.provider), events=[], created_at=now)
    session.add(run)
    session.flush()
    return run


def mark_interrupted(factory: sessionmaker) -> int:
    """On start-up: any run still 'running' belongs to a process that no longer exists."""
    with factory() as s:
        runs = list(s.scalars(select(Run).where(Run.status.in_(ACTIVE))))
        for r in runs:
            r.status, r.error_message, r.finished_at = "failed", "Interrupted by a restart.", utcnow()
        s.commit()
        return len(runs)


def _event(run: Run, text: str) -> None:
    run.events = [*run.events, {"at": utcnow().isoformat(timespec="seconds"), "text": text}]


def execute_run(run_id: int, session_factory: sessionmaker, service_factory: ServiceFactory, settings: Settings,
                crypto: Crypto, now: Optional[Callable[[], datetime]] = None) -> None:
    """Runs the LangGraph workflow for ``run_id``. Never raises: failures are stored on the run."""
    with session_factory() as session:
        run = session.get(Run, run_id)
        if run is None:
            return
        services = None
        try:
            user = session.get(User, run.user_id)
            row = get_or_create(session, user)
            run.status = "running"
            _event(run, f"started ({run.mode} mode, {row.provider})")
            session.commit()

            services = service_factory.build(session, user, row, run.mode)
            run.provider, run.model = services.llm.provider, services.llm.model
            run_settings = to_run_settings(user, row, crypto, run.mode)
            deps = GraphDeps(settings=run_settings, mail=services.mail, calendar=services.calendar,
                             llm=services.llm, triage=services.triage)
            if now:
                deps.now = now
            graph = build_graph(deps)

            seen, state = 0, {}
            for state in graph.stream({"trace": []}, stream_mode="values"):
                for line in state.get("trace", [])[seen:]:
                    _event(run, line)
                seen = len(state.get("trace", []))
                session.commit()

            analyses = state.get("analyses", [])
            window = state.get("window")
            run.window_label = window.label if window else ""
            run.emails_fetched = len(state.get("emails", []))
            run.emails_analyzed = sum(1 for a in analyses if a.source == "llm" and not a.error)
            run.local_skips = sum(1 for a in analyses if a.source == "local_model")
            run.error_count = sum(1 for a in analyses if a.error)
            run.llm_calls = services.llm.calls
            run.repair_rounds = state.get("repair_attempts", 0)

            for a in analyses:
                e = a.email
                feature = (build_feature_text(e) if row.collect_training_data and a.source == "llm" and not a.error
                           else None)
                session.add(EmailAnalysisRow(
                    run_id=run.id, thread_id=e.thread_id, subject=truncate(e.subject, 500), sender=truncate(e.sender, 300),
                    sender_email=e.sender_email, email_date=e.date, gmail_url=e.gmail_url, category=a.category,
                    owner=a.owner, fyi_category=a.fyi_category, summary=a.summary, action_items=a.action_items,
                    proposed_reply=a.proposed_reply, skip_reason=a.skip_reason, waiting_on=a.waiting_on,
                    error=a.error, source=a.source, confidence=a.confidence, feature_text=feature))
            session.add(Briefing(run_id=run.id, overview=state.get("overview", ""), html=state.get("html", ""),
                                 plain_text=state.get("plain", ""), sent=bool(state.get("sent_ok")),
                                 gmail_message_id=state.get("message_id") or None))
            # The watermark advances only now: the briefing was delivered and the results are stored.
            if run.mode == "full" and state.get("sent_ok"):
                user.last_run_epoch = state["run_epoch"]
            run.status, run.finished_at = "succeeded", utcnow()
            _event(run, "finished")
            session.commit()
        except Exception as exc:
            session.rollback()
            run = session.get(Run, run_id)
            message = str(exc) if isinstance(exc, ConfigError) else f"{type(exc).__name__}: {exc}"
            log.exception("Run %s failed", run_id)
            run.status, run.finished_at, run.error_message = "failed", utcnow(), truncate(message, 500)
            _event(run, f"failed: {truncate(message, 200)}")
            session.commit()
        finally:
            if services:
                services.close()


def launch_in_thread(run_id: int, session_factory: sessionmaker, service_factory: ServiceFactory, settings: Settings,
                     crypto: Crypto) -> threading.Thread:
    t = threading.Thread(target=execute_run, args=(run_id, session_factory, service_factory, settings, crypto),
                         name=f"mail-agent-run-{run_id}", daemon=True)
    t.start()
    return t
