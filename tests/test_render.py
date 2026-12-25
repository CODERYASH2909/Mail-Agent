from app.briefing.render import BriefingInput, build_briefing_html, build_briefing_plain_text
from app.domain import CalendarEvent, EmailAnalysis
from tests.helpers import make_email

XSS = '<script>alert(1)</script>"><img src=x onerror=alert(2)>'


def test_all_untrusted_fields_are_escaped():
    e = make_email(subject=XSS)
    e.sender = XSS
    e.gmail_url = 'https://mail.google.com/x"onmouseover="alert(3)'
    a = EmailAnalysis(e, category="action", owner="you", summary=XSS, action_items=[XSS], proposed_reply=XSS)
    w = EmailAnalysis(make_email(2, subject=XSS), category="action", owner="someone_else", summary=XSS, waiting_on=XSS)
    f = EmailAnalysis(make_email(3, subject=XSS), category="fyi", summary=XSS, fyi_category="finance")
    err = EmailAnalysis(make_email(4, subject=XSS), error=True, error_message=XSS, category="skip")
    ev = CalendarEvent(XSS, None, None, is_all_day=True, meet_link='https://meet.google.com/a"b')
    html = build_briefing_html(BriefingInput(persona=XSS, provider=XSS, today_label=XSS, overview=XSS,
                                             analyses=[a, w, f, err], events=[ev]))
    assert "<script>" not in html and "<img" not in html
    assert 'onmouseover="alert' not in html and 'onerror=alert' not in html.replace("&lt;img src=x onerror=alert(2)&gt;", "")
    assert "&lt;script&gt;" in html


def test_sections_and_counts():
    items = [EmailAnalysis(make_email(i), category="skip", skip_reason=r) for i, r in
             enumerate(["newsletter", "newsletter", "promo", "weird"], 1)]
    html = build_briefing_html(BriefingInput("Mail Agent", "gemini", "Monday, December 14", "Overview text here.", items))
    assert "Skipped: 4 emails (2 newsletters, 1 promos, 1 other)" in html
    assert "Requires Your Attention" not in html and "Powered by gemini" in html and "4 emails" in html


def test_plain_text_contains_all_sections():
    action = EmailAnalysis(make_email(1), category="action", owner="you", summary="Do it", action_items=["Send"],
                           proposed_reply="On it")
    wait = EmailAnalysis(make_email(2), category="action", owner="someone_else", summary="Wait", waiting_on="Nata")
    fyi = EmailAnalysis(make_email(3), category="fyi", summary="Info")
    skip = EmailAnalysis(make_email(4), category="skip")
    err = EmailAnalysis(make_email(5), error=True, error_message="boom", category="skip")
    text = build_briefing_plain_text(BriefingInput("Mail Agent", "claude", "Monday, December 14", "Overview.",
                                                   [action, wait, fyi, skip, err],
                                                   [CalendarEvent("Standup", None, None, True)]))
    for expected in ("TODAY'S SCHEDULE", "All day  Standup", "REQUIRES YOUR ATTENTION (1)", "-> Send", "Proposed reply:",
                     "WAITING ON OTHERS (1)", "Waiting on Nata", "WORTH READING (1)", "Skipped: 1 emails",
                     "COULD NOT ANALYZE (1)", "- Mail Agent"):
        assert expected in text, expected


def test_reply_link_is_a_well_formed_mailto():
    e = make_email(subject="Re: Hello", sender_email="bob@x.com")
    a = EmailAnalysis(e, category="action", owner="you", summary="s", proposed_reply="Hi & bye")
    html = build_briefing_html(BriefingInput("A", "claude", "d", "Overview text.", [a]))
    assert 'href="mailto:bob@x.com?subject=Re%3A%20Hello&amp;body=Hi%20%26%20bye"' in html
