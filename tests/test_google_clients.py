"""Exercise the real GmailService / CalendarService through googleapiclient with scripted HTTP responses."""
import base64
import email
import email.header
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from googleapiclient.http import HttpMockSequence

from app.google.calendar import CalendarService
from app.google.gmail import GmailService, extract_body, infer_recipient_role
from tests.helpers import ME, b64, gmail_message

UTC = ZoneInfo("UTC")
OK = {"status": "200", "content-type": "application/json"}


def r(obj):
    return (OK, json.dumps(obj))


def gmail(responses, **kw):
    http = HttpMockSequence(responses)
    svc = build("gmail", "v1", http=http, static_discovery=True)
    return GmailService(svc, ME, UTC, **kw), http


def test_recipient_role_inference():
    f = infer_recipient_role
    assert f("me@example.com", "", "a@x.com", ME) == "direct"
    assert f("a@x.com", "me@example.com", "b@x.com", ME) == "cc"
    assert f("me@example.com, a@x.com, b@x.com, c@x.com", "", "z@x.com", ME) == "group"
    assert f("me@example.com", "", ME, ME) == "self"
    assert f("a@x.com", "", ME, ME) == "sent"
    assert f("a@x.com", "", "z@x.com", ME) == "unknown"
    # exact matching: a look-alike address must not count as the user
    assert f("notme@example.com.evil.org", "", "z@x.com", ME) == "unknown"


def test_extract_body_prefers_plain_and_falls_back_to_html():
    plain = gmail_message("1", "t", "a@x.com", ME, "s", "Plain body", 1)["payload"]
    assert extract_body(plain) == "Plain body"
    html = gmail_message("1", "t", "a@x.com", ME, "s", "", 1, html="<p>Only <b>html</b></p>")["payload"]
    assert extract_body(html) == "Only html"


def test_search_threads_parses_latest_message_and_context():
    ts = 1_800_000_000_000
    thread = {"id": "T1", "messages": [
        gmail_message("m1", "T1", "Bob <bob@x.com>", ME, "Contract", "First message", ts - 2000),
        gmail_message("m2", "T1", f"Me <{ME}>", "bob@x.com", "Re: Contract", "Please send it", ts - 1000),
        gmail_message("m3", "T1", "Bob <bob@x.com>", f"{ME}, c@x.com", "Re: Contract", "Sent!", ts,
                      cc="d@x.com", extra_headers=[{"name": "List-Unsubscribe", "value": "<mailto:u@x.com>"}]),
        gmail_message("m4", "T1", f"Me <{ME}>", "bob@x.com", "Draft", "unsent", ts + 5, labels=["DRAFT"]),
    ]}
    svc, http = gmail([r({"threads": [{"id": "T1"}]}), r(thread)])
    emails = svc.search_threads("after:1 in:inbox", 10)
    assert len(emails) == 1
    e = emails[0]
    assert (e.thread_id, e.sender, e.sender_email, e.subject) == ("T1", "Bob", "bob@x.com", "Re: Contract")
    assert e.body == "Sent!" and e.is_thread and e.has_unsubscribe and e.recipient_role == "direct"
    assert e.cc_recipients == "d@x.com" and "Please send it" in e.thread_context and "First message" in e.thread_context
    assert e.gmail_url == "https://mail.google.com/mail/?authuser=me%40example.com#inbox/T1"


def test_search_threads_latest_message_by_user_is_role_sent_and_truncates_body():
    ts = 1_800_000_000_000
    thread = {"id": "T2", "messages": [
        gmail_message("m1", "T2", f"Me <{ME}>", "bob@x.com", "Ask", "x" * 5000, ts)]}
    svc, _ = gmail([r({"threads": [{"id": "T2"}]}), r(thread)], max_body_chars=100)
    e = svc.search_threads("q", 5)[0]
    assert e.recipient_role == "sent" and len(e.body) == 100 and e.body.endswith("...")


def test_search_threads_empty():
    svc, _ = gmail([r({"resultSizeEstimate": 0})])
    assert svc.search_threads("q", 5) == []


def test_count_threads_and_error_handling():
    svc, _ = gmail([r({"threads": [{"id": "a"}, {"id": "b"}]})])
    assert svc.count_threads("q") == 2
    svc, _ = gmail([({"status": "500"}, "{}")])
    assert svc.count_threads("q") == 0


def test_fetch_sent_context_drops_quoted_tail_and_sorts():
    ts = 1_800_000_000_000
    body = "Can you send the contract?\n\nOn Mon, Dec 7, 2026 at 9:00 AM Bob <bob@x.com> wrote:\n> old stuff"
    msgs = {"messages": [{"id": "a"}, {"id": "b"}]}
    m_a = gmail_message("a", "T1", f"Me <{ME}>", "bob@x.com", "Contract", body, ts - 5000, labels=["SENT"])
    m_b = gmail_message("b", "T2", f"Me <{ME}>", "carol@x.com", "Budget", "Approved.", ts, labels=["SENT"])
    svc, _ = gmail([r(msgs), r(m_a), r(m_b)])
    items = svc.fetch_sent_context(5, 10)
    assert [i.subject for i in items] == ["Budget", "Contract"]  # newest first
    assert items[1].snippet == "Can you send the contract?" and items[1].thread_id == "T1"
    assert svc.fetch_sent_context(0, 10) == []


def test_add_label_creates_label_once_and_modifies_threads():
    svc, http = gmail([r({"labels": [{"id": "L1", "name": "Other"}]}), r({"id": "L9", "name": "Mail Agent/Skipped"}),
                       r({}), r({})])
    assert svc.add_label("Mail Agent/Skipped", ["t1", "t2"]) == 2
    assert svc.add_label("Mail Agent/Skipped", []) == 0


def test_add_label_reuses_existing_label():
    svc, _ = gmail([r({"labels": [{"id": "L7", "name": "Mail Agent/Skipped"}]}), r({})])
    assert svc.add_label("Mail Agent/Skipped", ["t1"]) == 1


def test_send_briefing_builds_valid_multipart_message():
    svc, http = gmail([r({"id": "sent-1"})])
    captured = {}
    orig = http.request

    def spy(uri, method="GET", body=None, headers=None, **kw):
        captured["body"] = body
        return orig(uri, method=method, body=body, headers=headers, **kw)

    http.request = spy
    msg_id = svc.send_briefing("Mail Agent — Monday, December 14", "plain text", "<p>héllo</p>", "Mail Agent")
    assert msg_id == "sent-1"
    raw = json.loads(captured["body"])["raw"]
    parsed = email.message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    assert parsed["To"] == ME and "Mail Agent" in parsed["From"] and parsed.is_multipart()
    assert str(email.header.make_header(email.header.decode_header(parsed["Subject"]))) == "Mail Agent — Monday, December 14"
    kinds = {p.get_content_type(): p.get_payload(decode=True).decode() for p in parsed.walk() if not p.is_multipart()}
    assert kinds["text/plain"].strip() == "plain text" and "héllo" in kinds["text/html"]


def calendar(responses):
    svc = build("calendar", "v3", http=HttpMockSequence(responses), static_discovery=True)
    return CalendarService(svc, ZoneInfo("Europe/Bucharest"))


def test_calendar_today_events():
    payload = {"items": [
        {"summary": "Standup", "start": {"dateTime": "2026-12-14T09:00:00Z"}, "end": {"dateTime": "2026-12-14T09:15:00Z"},
         "hangoutLink": "https://meet.google.com/aaa-bbbb-ccc"},
        {"summary": "Holiday", "start": {"date": "2026-12-14"}, "end": {"date": "2026-12-15"}},
        {"summary": "Cancelled", "status": "cancelled", "start": {"dateTime": "2026-12-14T10:00:00Z"}},
        {"start": {"dateTime": "2026-12-14T12:00:00+02:00"}, "end": {"dateTime": "2026-12-14T13:00:00+02:00"},
         "description": "Join https://meet.google.com/zzz-yyyy-xxx", "location": "Room 4"},
    ]}
    cal = calendar([r(payload)])
    events = cal.today_events(datetime(2026, 12, 14, 6, 0, tzinfo=ZoneInfo("UTC")))
    assert [e.title for e in events] == ["Standup", "Holiday", "(no title)"]
    assert events[0].time_label == "11:00 AM"  # 09:00Z shown in the user's zone (UTC+2)
    assert events[0].meet_link.endswith("aaa-bbbb-ccc")
    assert events[1].is_all_day and events[1].time_label == "All day"
    assert events[2].meet_link == "https://meet.google.com/zzz-yyyy-xxx" and events[2].location == "Room 4"


def test_calendar_failure_returns_empty_and_timezone_lookup():
    assert calendar([({"status": "403"}, "{}")]).today_events(datetime(2026, 1, 1, tzinfo=UTC)) == []
    assert calendar([r({"value": "Europe/Paris"})]).account_timezone() == "Europe/Paris"
