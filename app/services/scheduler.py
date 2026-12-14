"""Daily scheduling. Cloud Scheduler (or cron) calls ``run_due`` hourly; it decides who is due."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models import Run, User, UserSettings
from app.services.runner import RunConflict, create_run

log = logging.getLogger(__name__)

CATCH_UP_HOURS = 3  # a missed slot is still served up to this many hours late, never later the same day


def _local(dt: datetime, tz: ZoneInfo) -> datetime:
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(tz)


def is_due(session: Session, user: User, row: UserSettings, now_utc: datetime) -> bool:
    if not (row.schedule_enabled and user.encrypted_credentials):
        return False
    tz = ZoneInfo(user.timezone or "UTC")
    local_now = _local(now_utc, tz)
    if not (row.briefing_hour <= local_now.hour < row.briefing_hour + CATCH_UP_HOURS):
        return False
    runs = session.scalars(select(Run).where(Run.user_id == user.id, Run.trigger == "schedule",
                                            Run.mode == "full", Run.status != "failed"))
    return not any(_local(r.created_at, tz).date() == local_now.date() for r in runs)


def run_due(session_factory: sessionmaker, execute: Callable[[int], None], now_utc: datetime | None = None) -> list[dict]:
    """Executes (synchronously) the briefing for every user who is due. Returns a summary per user."""
    now_utc = now_utc or datetime.now(timezone.utc)
    results: list[dict] = []
    with session_factory() as s:
        pairs = s.execute(select(User, UserSettings).join(UserSettings, UserSettings.user_id == User.id)).all()
        due = [(u, r) for u, r in pairs if is_due(s, u, r, now_utc)]
        for user, _ in due:
            try:
                run = create_run(s, user, "full", "schedule", now=now_utc)
                s.commit()
                results.append({"user_id": user.id, "run_id": run.id})
            except RunConflict:
                results.append({"user_id": user.id, "skipped": "run already in progress"})
    for item in results:
        if "run_id" in item:
            execute(item["run_id"])
            with session_factory() as s:
                item["status"] = s.get(Run, item["run_id"]).status
    return results


async def scheduler_loop(session_factory: sessionmaker, execute: Callable[[int], None], interval: int = 300) -> None:
    """Optional in-process scheduler for single-instance deployments (docker compose / VM)."""
    while True:
        try:
            await asyncio.to_thread(run_due, session_factory, execute)
        except Exception:  # keep the loop alive
            log.exception("Scheduler tick failed")
        await asyncio.sleep(interval)
