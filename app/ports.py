"""Interfaces the agent graph depends on. Real implementations live in ``app.google``."""
from __future__ import annotations

from datetime import datetime
from typing import Optional, Protocol

from app.domain import CalendarEvent, EmailData, SentItem


class MailPort(Protocol):
    user_email: str

    def search_threads(self, query: str, max_results: int) -> list[EmailData]: ...

    def count_threads(self, query: str, limit: int = 100) -> int: ...

    def fetch_sent_context(self, days: int, max_items: int) -> list[SentItem]: ...

    def add_label(self, label_name: str, thread_ids: list[str]) -> int: ...

    def send_briefing(self, subject: str, plain: str, html: str, from_name: str) -> str: ...


class CalendarPort(Protocol):
    def today_events(self, now: datetime) -> list[CalendarEvent]: ...


class TriagePort(Protocol):
    """Local (PyTorch) pre-filter. Returns (label, confidence) or None when it declines to decide."""

    def decide(self, email: EmailData) -> Optional[tuple[str, float]]: ...
