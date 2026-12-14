"""Plain data objects shared by the agents, Google clients and renderer."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

CATEGORIES = ("action", "fyi", "skip")
FYI_CATEGORIES = ("finance", "team", "system", "other")
OWNERS = ("you", "someone_else", "unclear")
SKIP_REASONS = ("newsletter", "promo", "notification", "system", "error", "other", "filtered")
RECIPIENT_ROLES = ("direct", "cc", "group", "self", "sent", "unknown")


@dataclass
class EmailData:
    """One inbox thread, represented by its latest message plus condensed context."""

    thread_id: str
    sender: str
    sender_email: str
    subject: str
    date: str
    body: str
    gmail_url: str
    is_thread: bool = False
    to_recipients: str = ""
    cc_recipients: str = ""
    recipient_role: str = "unknown"
    thread_context: str = ""
    has_unsubscribe: bool = False
    message_ts: int = 0


@dataclass
class SentItem:
    """One recently sent message, used as context for the model."""

    date: str
    to: str
    subject: str
    snippet: str
    thread_id: str
    ts: int = 0


@dataclass
class CalendarEvent:
    title: str
    start: Optional[datetime]
    end: Optional[datetime]
    is_all_day: bool = False
    location: Optional[str] = None
    meet_link: Optional[str] = None

    @property
    def time_label(self) -> str:
        if self.is_all_day or self.start is None:
            return "All day"
        h = self.start.hour % 12 or 12
        return f"{h}:{self.start:%M %p}"


@dataclass
class ScanWindow:
    since_epoch: int
    hours: int
    label: str
    from_last_run: bool = False
    capped: bool = False


@dataclass
class EmailAnalysis:
    """The agent's structured judgement about one email."""

    email: EmailData
    category: str = "fyi"
    summary: str = ""
    action_items: list[str] = field(default_factory=list)
    proposed_reply: Optional[str] = None
    skip_reason: Optional[str] = None
    fyi_category: str = "other"
    owner: str = "unclear"
    waiting_on: Optional[str] = None
    error: bool = False
    error_message: Optional[str] = None
    source: str = "llm"  # "llm" | "local_model"
    confidence: Optional[float] = None

    @property
    def bucket(self) -> str:
        """Section of the briefing this analysis belongs to."""
        if self.error:
            return "error"
        if self.category == "action":
            return "waiting" if self.owner == "someone_else" else "action"
        return self.category  # "fyi" | "skip"
