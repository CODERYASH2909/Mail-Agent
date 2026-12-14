"""Google Calendar access (replaces Apps Script's CalendarApp)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.domain import CalendarEvent
from app.utils import find_meet_link

log = logging.getLogger(__name__)


def _parse_time(node: dict, tz: ZoneInfo) -> tuple[Optional[datetime], bool]:
    if "dateTime" in node:
        return datetime.fromisoformat(node["dateTime"].replace("Z", "+00:00")).astimezone(tz), False
    if "date" in node:
        return datetime.fromisoformat(node["date"]).replace(tzinfo=tz), True
    return None, False


class CalendarService:
    """Implements :class:`app.ports.CalendarPort`."""

    def __init__(self, service: Any, tz: ZoneInfo) -> None:
        self._svc = service
        self._tz = tz

    @classmethod
    def from_credentials(cls, credentials: Any, tz: ZoneInfo):
        return cls(build("calendar", "v3", credentials=credentials, cache_discovery=False), tz)

    def account_timezone(self) -> Optional[str]:
        try:
            return self._svc.settings().get(setting="timezone").execute().get("value")
        except HttpError as exc:
            log.warning("Could not read calendar timezone: %s", exc)
            return None

    def today_events(self, now: datetime) -> list[CalendarEvent]:
        """Remaining events of today (until local midnight) from the primary calendar."""
        now = now.astimezone(self._tz)
        end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=999000)
        try:
            resp = self._svc.events().list(
                calendarId="primary", timeMin=now.isoformat(), timeMax=end_of_day.isoformat(),
                singleEvents=True, orderBy="startTime", maxResults=50,
            ).execute()
        except HttpError as exc:
            log.warning("Calendar fetch failed: %s", exc)
            return []
        events: list[CalendarEvent] = []
        for item in resp.get("items", []):
            if item.get("status") == "cancelled":
                continue
            start, all_day = _parse_time(item.get("start", {}), self._tz)
            end, _ = _parse_time(item.get("end", {}), self._tz)
            video = next((e.get("uri") for e in (item.get("conferenceData") or {}).get("entryPoints", [])
                          if e.get("entryPointType") == "video"), None)
            events.append(CalendarEvent(
                title=item.get("summary") or "(no title)",
                start=start, end=end, is_all_day=all_day,
                location=item.get("location"),
                meet_link=item.get("hangoutLink") or video
                or find_meet_link(item.get("description"), item.get("location")),
            ))
        return events
