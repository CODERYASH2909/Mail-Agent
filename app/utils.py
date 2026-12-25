"""Small, dependency-free helpers (ports of the original utils.gs)."""
from __future__ import annotations

import html as _html
import json
import re
from datetime import datetime
from email.utils import getaddresses
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import quote


def esc(value: Any) -> str:
    """HTML-escape any value for safe inclusion in markup or attributes."""
    if value is None:
        return ""
    return _html.escape(str(value), quote=True)


def truncate(text: Optional[str], max_len: int) -> str:
    if not text:
        return ""
    text = str(text)
    if len(text) <= max_len:
        return text
    return text[: max(0, max_len - 3)] + "..."


class _TextExtractor(HTMLParser):
    _SKIP = {"script", "style", "head", "title"}
    _BREAK = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BREAK:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self._BREAK:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def strip_html(text: Optional[str]) -> str:
    """Convert HTML to readable plain text (drops script/style, decodes entities)."""
    if not text:
        return ""
    parser = _TextExtractor()
    try:
        parser.feed(text)
        parser.close()
    except Exception:  # malformed markup: fall back to a crude strip
        return re.sub(r"\s{2,}", " ", re.sub(r"<[^>]+>", " ", text)).strip()
    return re.sub(r"\s+", " ", "".join(parser.parts)).strip()


def extract_email_address(from_str: Optional[str]) -> str:
    """Return the lower-cased address from ``Name <addr>`` (or the raw string)."""
    if not from_str:
        return ""
    addrs = getaddresses([from_str])
    if addrs and addrs[0][1]:
        return addrs[0][1].strip().lower()
    return from_str.strip().lower()


def extract_display_name(from_str: Optional[str]) -> str:
    """Return the display name from ``Name <addr>``, falling back to the address."""
    if not from_str:
        return ""
    addrs = getaddresses([from_str])
    if addrs and addrs[0][0].strip():
        return addrs[0][0].strip()
    return extract_email_address(from_str)


def parse_addresses(header: Optional[str]) -> list[str]:
    """All lower-cased e-mail addresses contained in a To/Cc header value."""
    if not header:
        return []
    return [a.strip().lower() for _, a in getaddresses([header]) if a.strip()]


def build_gmail_url(thread_id: str, account_email: str) -> str:
    return f"https://mail.google.com/mail/?authuser={quote(account_email)}#inbox/{thread_id}"


def build_mailto_link(to_email: str, subject: str, body: str) -> str:
    """mailto: link; the address itself must not be percent-encoded (breaks Gmail's To: field)."""
    return f"mailto:{to_email}?subject={quote(subject, safe='')}&body={quote(truncate(body, 1500), safe='')}"


_MEET_RE = re.compile(r"https://meet\.google\.com/[a-z\-]+", re.I)


def find_meet_link(*sources: Optional[str]) -> Optional[str]:
    for s in sources:
        if s:
            m = _MEET_RE.search(s)
            if m:
                return m.group(0)
    return None


def safe_json_parse(text: Optional[str]) -> Optional[dict]:
    """Parse a JSON object from model output that may include fences or surrounding prose."""
    if not text:
        return None

    def _try(candidate: str) -> Optional[dict]:
        try:
            value = json.loads(candidate)
        except (ValueError, TypeError):
            return None
        return value if isinstance(value, dict) else None

    direct = _try(text.strip())
    if direct is not None:
        return direct

    # Strip an opening fence (with or without closing fence)
    after_fence = re.sub(r"^[\s\S]*?```(?:json)?\s*", "", text, count=1)
    after_fence = re.sub(r"```[\s\S]*$", "", after_fence)
    if after_fence != text:
        parsed = _try(after_fence.strip())
        if parsed is not None:
            return parsed

    brace = re.search(r"\{[\s\S]*\}", text)
    if brace:
        parsed = _try(brace.group(0))
        if parsed is not None:
            return parsed
    return None


def fmt_dt(dt: datetime) -> str:
    """'Mon May 26, 10:30 AM'"""
    return f"{dt:%a %b} {dt.day}, {dt.hour % 12 or 12}:{dt:%M %p}"


def fmt_today(dt: datetime) -> str:
    """'Monday, May 26'"""
    return f"{dt:%A, %B} {dt.day}"
