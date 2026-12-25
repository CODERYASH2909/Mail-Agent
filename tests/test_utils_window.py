from datetime import datetime
from zoneinfo import ZoneInfo

from app.agents.window import compute_scan_window, fixed_window
from app.domain import CalendarEvent
from app.utils import (build_mailto_link, esc, extract_display_name, extract_email_address, find_meet_link,
                       parse_addresses, safe_json_parse, strip_html, truncate)

UTC = ZoneInfo("UTC")


def test_safe_json_parse_variants():
    assert safe_json_parse('{"a": 1}') == {"a": 1}
    assert safe_json_parse('```json\n{"a": 2}\n```') == {"a": 2}
    assert safe_json_parse('```json\n{"a": 3}') == {"a": 3}  # truncated fence
    assert safe_json_parse('Sure! Here you go: {"a": 4} Hope that helps') == {"a": 4}
    assert safe_json_parse("[1, 2]") is None  # arrays are not objects
    assert safe_json_parse("not json") is None
    assert safe_json_parse("") is None and safe_json_parse(None) is None


def test_address_helpers():
    assert extract_email_address('"Bob, Jr." <Bob@Corp.com>') == "bob@corp.com"
    assert extract_display_name("Bob Smith <bob@corp.com>") == "Bob Smith"
    assert extract_display_name("bob@corp.com") == "bob@corp.com"
    assert parse_addresses('A <a@x.com>, "B, C" <b@x.com>') == ["a@x.com", "b@x.com"]


def test_strip_html_drops_script_and_decodes_entities():
    html = "<html><head><style>p{}</style></head><body><p>Hi &amp; welcome</p><script>evil()</script><div>Bye</div></body></html>"
    assert strip_html(html) == "Hi & welcome Bye"


def test_truncate_esc_mailto_meet():
    assert truncate("abcdefghij", 8) == "abcde..."
    assert truncate("abc", 8) == "abc" and truncate(None, 5) == ""
    assert esc('<a href="x">&</a>') == "&lt;a href=&quot;x&quot;&gt;&amp;&lt;/a&gt;"
    link = build_mailto_link("a@b.com", "Re: Hi there", "Line 1\nLine 2")
    assert link.startswith("mailto:a@b.com?subject=Re%3A%20Hi%20there&body=Line%201%0ALine%202")
    assert find_meet_link(None, "join https://meet.google.com/abc-defg-hij now") == "https://meet.google.com/abc-defg-hij"


def test_calendar_time_label():
    e = CalendarEvent("x", datetime(2026, 12, 14, 14, 5, tzinfo=UTC), None)
    assert e.time_label == "2:05 PM"
    assert CalendarEvent("x", None, None, is_all_day=True).time_label == "All day"


def test_scan_window_first_run_uses_hours_back():
    now = 1_800_000_000
    w = compute_scan_window(None, now, 20, 96, UTC)
    assert (w.since_epoch, w.hours, w.from_last_run, w.capped) == (now - 20 * 3600, 20, False, False)
    assert w.label == "the last 20 hours"


def test_scan_window_from_watermark_and_cap():
    now = 1_800_000_000
    w = compute_scan_window(now - 5 * 3600, now, 20, 96, UTC)
    assert w.since_epoch == now - 5 * 3600 and w.from_last_run and not w.capped and w.hours == 5
    assert w.label.startswith("since the last briefing")
    capped = compute_scan_window(now - 200 * 3600, now, 20, 96, UTC)
    assert capped.capped and capped.hours == 96 and capped.since_epoch == now - 96 * 3600 and not capped.from_last_run


def test_scan_window_ignores_future_watermark():
    now = 1_800_000_000
    w = compute_scan_window(now + 10 * 3600, now, 20, 96, UTC)
    assert not w.from_last_run and w.hours == 20


def test_fixed_window():
    assert fixed_window(1000 * 3600, 4).since_epoch == 996 * 3600
