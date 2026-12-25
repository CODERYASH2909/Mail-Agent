"""Gmail access through the Gmail REST API (replaces Apps Script's GmailApp)."""
from __future__ import annotations

import base64
import logging
import re
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any, Optional
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.domain import EmailData, SentItem
from app.utils import (build_gmail_url, extract_display_name, extract_email_address, fmt_dt, parse_addresses,
                       strip_html, truncate)

log = logging.getLogger(__name__)

_QUOTED_TAIL = re.compile(r"\r?\n(On .{5,120} wrote:|-{3,} ?Forwarded|From: )")


def _decode_part(part: dict) -> str:
    data = (part.get("body") or {}).get("data")
    if not data:
        return ""
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    charset = "utf-8"
    for h in part.get("headers") or []:
        if h.get("name", "").lower() == "content-type":
            m = re.search(r"charset=\"?([\w\-]+)", h.get("value", ""), re.I)
            if m:
                charset = m.group(1)
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _walk(payload: dict, mime: str) -> list[str]:
    found: list[str] = []
    if (payload.get("mimeType") or "").lower() == mime:
        text = _decode_part(payload)
        if text:
            found.append(text)
    for child in payload.get("parts") or []:
        found.extend(_walk(child, mime))
    return found


def extract_body(payload: dict) -> str:
    """Plain-text body of a Gmail message payload; falls back to stripped HTML."""
    plain = "\n".join(_walk(payload, "text/plain")).strip()
    if plain:
        return plain
    html = "\n".join(_walk(payload, "text/html"))
    return strip_html(html)


def header_map(payload: dict) -> dict[str, str]:
    return {h["name"].lower(): h.get("value", "") for h in payload.get("headers") or [] if "name" in h}


def infer_recipient_role(to_field: str, cc_field: str, sender_email: str, me: str) -> str:
    """The user's role as recipient: direct | cc | group | self | sent | unknown."""
    me = me.lower()
    to_addrs = parse_addresses(to_field)
    cc_addrs = parse_addresses(cc_field)
    in_to, in_cc = me in to_addrs, me in cc_addrs
    if sender_email.lower() == me:
        others = [a for a in to_addrs + cc_addrs if a != me]
        return "self" if not others else "sent"
    if in_cc and not in_to:
        return "cc"
    if in_to:
        return "group" if len(to_addrs) > 3 else "direct"
    return "unknown"


class GmailService:
    """Implements :class:`app.ports.MailPort` on top of ``googleapiclient``."""

    def __init__(self, service: Any, user_email: str, tz: ZoneInfo, max_body_chars: int = 2000) -> None:
        self._svc = service
        self.user_email = user_email.lower()
        self._tz = tz
        self._max_body = max_body_chars

    @classmethod
    def from_credentials(cls, credentials: Any, user_email: str, tz: ZoneInfo, max_body_chars: int = 2000):
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        return cls(service, user_email, tz, max_body_chars)

    # ------------------------------------------------------------------ reading
    def search_threads(self, query: str, max_results: int) -> list[EmailData]:
        ids: list[str] = []
        token: Optional[str] = None
        while len(ids) < max_results:
            resp = self._svc.users().threads().list(
                userId="me", q=query, maxResults=min(100, max_results - len(ids)), pageToken=token
            ).execute()
            ids.extend(t["id"] for t in resp.get("threads", []))
            token = resp.get("nextPageToken")
            if not token:
                break
        emails: list[EmailData] = []
        for thread_id in ids[:max_results]:
            try:
                thread = self._svc.users().threads().get(userId="me", id=thread_id, format="full").execute()
                parsed = self.parse_thread(thread)
                if parsed:
                    emails.append(parsed)
            except HttpError as exc:
                log.warning("Failed to read thread %s: %s", thread_id, exc)
        return emails

    def parse_thread(self, thread: dict) -> Optional[EmailData]:
        messages = [m for m in thread.get("messages", []) if "DRAFT" not in (m.get("labelIds") or [])]
        if not messages:
            return None
        messages.sort(key=lambda m: int(m.get("internalDate", 0)))
        msg = messages[-1]
        payload = msg.get("payload") or {}
        h = header_map(payload)

        from_raw = h.get("from", "")
        sender_email = extract_email_address(from_raw)
        to_field, cc_field = h.get("to", ""), h.get("cc", "")
        ts = int(msg.get("internalDate", 0)) // 1000
        body = truncate(extract_body(payload).strip(), self._max_body)

        context = ""
        if len(messages) > 1:
            prior = messages[max(0, len(messages) - 6): -1]
            parts = []
            for m in prior:
                mp = m.get("payload") or {}
                snippet = truncate(extract_body(mp).strip() or m.get("snippet", ""), 150)
                parts.append(f"{extract_display_name(header_map(mp).get('from', ''))}: {snippet}")
            context = truncate(" → ".join(parts), 800)

        return EmailData(
            thread_id=thread["id"],
            sender=extract_display_name(from_raw) or sender_email,
            sender_email=sender_email,
            subject=h.get("subject") or "(no subject)",
            date=fmt_dt(datetime.fromtimestamp(ts, self._tz)),
            body=body,
            gmail_url=build_gmail_url(thread["id"], self.user_email),
            is_thread=len(messages) > 1,
            to_recipients=to_field,
            cc_recipients=cc_field,
            recipient_role=infer_recipient_role(to_field, cc_field, sender_email, self.user_email),
            thread_context=context,
            has_unsubscribe="list-unsubscribe" in h,
            message_ts=ts,
        )

    def count_threads(self, query: str, limit: int = 100) -> int:
        try:
            resp = self._svc.users().threads().list(userId="me", q=query, maxResults=limit).execute()
            return len(resp.get("threads", []))
        except HttpError as exc:
            log.warning("Thread count failed: %s", exc)
            return 0

    def fetch_sent_context(self, days: int, max_items: int) -> list[SentItem]:
        """Compact one-liners of what the user wrote recently (newest first)."""
        if not days or days < 1 or max_items < 1:
            return []
        items: list[SentItem] = []
        try:
            resp = self._svc.users().messages().list(
                userId="me", q=f"in:sent newer_than:{days}d", maxResults=min(max_items, 100)
            ).execute()
            for ref in resp.get("messages", []):
                msg = self._svc.users().messages().get(userId="me", id=ref["id"], format="full").execute()
                payload = msg.get("payload") or {}
                h = header_map(payload)
                if extract_email_address(h.get("from", "")) != self.user_email:
                    continue
                text = extract_body(payload)
                text = _QUOTED_TAIL.split(text)[0]
                ts = int(msg.get("internalDate", 0)) // 1000
                items.append(SentItem(
                    date=fmt_dt(datetime.fromtimestamp(ts, self._tz)),
                    to=truncate(h.get("to", ""), 80),
                    subject=h.get("subject") or "(no subject)",
                    snippet=truncate(re.sub(r"\s+", " ", text).strip(), 200),
                    thread_id=msg.get("threadId", ""),
                    ts=ts,
                ))
        except HttpError as exc:
            log.warning("Sent-context fetch failed: %s", exc)
            return []
        items.sort(key=lambda s: s.ts, reverse=True)
        return items[:max_items]

    # ------------------------------------------------------------------ writing
    def _ensure_label(self, name: str) -> str:
        labels = self._svc.users().labels().list(userId="me").execute().get("labels", [])
        for label in labels:
            if label.get("name") == name:
                return label["id"]
        created = self._svc.users().labels().create(userId="me", body={
            "name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"}).execute()
        return created["id"]

    def add_label(self, label_name: str, thread_ids: list[str]) -> int:
        """Apply a label (created on demand) to threads. Returns how many were labelled."""
        if not thread_ids:
            return 0
        label_id = self._ensure_label(label_name)
        done = 0
        for tid in thread_ids:
            try:
                self._svc.users().threads().modify(userId="me", id=tid, body={"addLabelIds": [label_id]}).execute()
                done += 1
            except HttpError as exc:
                log.warning("Could not label thread %s: %s", tid, exc)
        return done

    def send_briefing(self, subject: str, plain: str, html: str, from_name: str) -> str:
        msg = EmailMessage()
        msg["To"] = self.user_email
        msg["From"] = formataddr((from_name, self.user_email))
        msg["Subject"] = subject
        msg.set_content(plain)
        msg.add_alternative(html, subtype="html")
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        sent = self._svc.users().messages().send(userId="me", body={"raw": raw}).execute()
        return sent.get("id", "")
