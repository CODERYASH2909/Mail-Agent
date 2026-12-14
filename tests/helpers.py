"""Test doubles. They live only in the test suite - the application itself contains no mock behaviour."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Callable, Optional
from zoneinfo import ZoneInfo

import httpx

from app.domain import CalendarEvent, EmailData, SentItem
from app.llm.client import LLMClient

UTC = ZoneInfo("UTC")
ME = "me@example.com"


def make_email(n: int = 1, *, sender_email: str = "alice@corp.com", subject: Optional[str] = None, body: str = "Hello",
               role: str = "direct", unsub: bool = False, thread: bool = False, to: str = ME) -> EmailData:
    return EmailData(thread_id=f"t{n}", sender=sender_email.split("@")[0].title(), sender_email=sender_email,
                     subject=subject or f"Subject {n}", date="Mon Dec 14, 7:00 AM", body=body,
                     gmail_url=f"https://mail.google.com/mail/?authuser={ME}#inbox/t{n}", is_thread=thread,
                     to_recipients=to, recipient_role=role, has_unsubscribe=unsub, message_ts=1_700_000_000 + n)


class FakeMail:
    """In-memory mailbox implementing app.ports.MailPort."""

    def __init__(self, emails: list[EmailData], sent: Optional[list[SentItem]] = None, non_primary: int = 0,
                 fail_send: bool = False) -> None:
        self.user_email = ME
        self.emails, self.sent_items, self.non_primary = emails, sent or [], non_primary
        self.queries: list[tuple[str, int]] = []
        self.labels: list[tuple[str, list[str]]] = []
        self.sent_briefings: list[dict] = []
        self.fail_send = fail_send

    def search_threads(self, query: str, max_results: int) -> list[EmailData]:
        self.queries.append((query, max_results))
        return list(self.emails[:max_results])

    def count_threads(self, query: str, limit: int = 100) -> int:
        self.queries.append((query, limit))
        return self.non_primary

    def fetch_sent_context(self, days: int, max_items: int) -> list[SentItem]:
        return self.sent_items[:max_items]

    def add_label(self, label_name: str, thread_ids: list[str]) -> int:
        self.labels.append((label_name, thread_ids))
        return len(thread_ids)

    def send_briefing(self, subject: str, plain: str, html: str, from_name: str) -> str:
        if self.fail_send:
            raise RuntimeError("gmail send failed")
        self.sent_briefings.append({"subject": subject, "plain": plain, "html": html, "from_name": from_name})
        return f"msg-{len(self.sent_briefings)}"


class FakeCalendar:
    def __init__(self, events: Optional[list[CalendarEvent]] = None) -> None:
        self.events = events or []

    def today_events(self, now: datetime) -> list[CalendarEvent]:
        return self.events


def claude_json(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def make_llm(handler: Callable[[str, str], str], provider: str = "claude", rpm: int = 100000) -> LLMClient:
    """A real LLMClient wired to an httpx MockTransport. ``handler(prompt, system)`` returns the model text.

    The handler may raise ``httpx.HTTPStatusError``-like behaviour by returning an httpx.Response instead.
    """
    calls: list[dict] = []

    def transport(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        prompt = payload["messages"][0]["content"]
        out = handler(prompt, payload.get("system", ""))
        if isinstance(out, httpx.Response):
            return out
        return httpx.Response(200, json=claude_json(out))

    client = LLMClient(provider, "sk-test-key", http=httpx.Client(transport=httpx.MockTransport(transport)),
                       rpm=rpm, sleep=lambda s: None)
    client.recorded = calls  # type: ignore[attr-defined]
    return client


def analysis_json(category: str = "fyi", **over) -> str:
    base = {"category": category, "summary": "A summary.", "actionItems": [], "proposedReply": None,
            "skipReason": None, "fyiCategory": "other", "owner": "unclear", "waitingOn": None}
    base.update(over)
    return json.dumps(base)


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def gmail_message(mid: str, thread: str, frm: str, to: str, subject: str, body: str, ts_ms: int, *,
                  cc: str = "", labels: Optional[list[str]] = None, html: Optional[str] = None,
                  extra_headers: Optional[list[dict]] = None) -> dict:
    headers = [{"name": "From", "value": frm}, {"name": "To", "value": to}, {"name": "Subject", "value": subject}]
    if cc:
        headers.append({"name": "Cc", "value": cc})
    headers += extra_headers or []
    if html is not None:
        payload = {"mimeType": "multipart/alternative", "headers": headers, "parts": [
            {"mimeType": "text/html", "body": {"data": b64(html)}}]}
    else:
        payload = {"mimeType": "multipart/alternative", "headers": headers, "parts": [
            {"mimeType": "text/plain", "body": {"data": b64(body)}},
            {"mimeType": "text/html", "body": {"data": b64("<p>ignored</p>")}}]}
    return {"id": mid, "threadId": thread, "internalDate": str(ts_ms), "labelIds": labels or ["INBOX"],
            "snippet": body[:50], "payload": payload}
