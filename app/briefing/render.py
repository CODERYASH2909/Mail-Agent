"""HTML and plain-text rendering of the briefing (port of briefing.gs; inline CSS for e-mail clients)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.domain import CalendarEvent, EmailAnalysis
from app.utils import build_mailto_link, esc

COLORS = {
    "bg": "#f8fafc", "card": "#ffffff", "accent": "#3b82f6", "accentLight": "#60a5fa", "headline": "#0f172a",
    "text": "#334155", "textMuted": "#94a3b8", "border": "#e2e8f0", "actionBg": "#eff6ff",
    "actionBorder": "#93c5fd", "fyiBg": "#ffffff", "fyiBorder": "#e2e8f0", "waitingBg": "#faf5ff",
    "waitingBorder": "#c4b5fd", "replyBg": "#f1f5f9", "errorBg": "#fef2f2", "skipText": "#94a3b8",
}
FONT_HEADLINE = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
FONT_BODY = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
SKIP_LABELS = {"newsletter": "newsletters", "promo": "promos", "notification": "notifications",
               "system": "system", "other": "other", "filtered": "filtered locally"}
SKIP_ORDER = ["newsletter", "promo", "notification", "system", "filtered", "other"]


@dataclass
class BriefingInput:
    persona: str
    provider: str
    today_label: str
    overview: str
    analyses: list[EmailAnalysis]
    events: list[CalendarEvent] = field(default_factory=list)
    augur_html: str = ""


def _divider() -> str:
    return f'<hr style="border:none;border-top:1px solid {COLORS["border"]};margin:16px 0">'


def _headline(text: str) -> str:
    return (f'<div style="font-family:{FONT_HEADLINE};font-size:11px;font-weight:700;text-transform:uppercase;'
            f'letter-spacing:1.5px;color:{COLORS["accent"]}">{esc(text)}</div>')


def augur_headline(text: str) -> str:
    return _headline(text)


def divider() -> str:
    return _divider()


def _group(analyses: list[EmailAnalysis]) -> dict[str, list[EmailAnalysis]]:
    groups: dict[str, list[EmailAnalysis]] = {"action": [], "waiting": [], "fyi": [], "skip": [], "error": []}
    for a in analyses:
        groups[a.bucket].append(a)
    return groups


def _subject_link(a: EmailAnalysis, size: int, weight: int = 600) -> str:
    return (f'<a href="{esc(a.email.gmail_url)}" style="color:{COLORS["headline"]};text-decoration:none;'
            f'font-family:{FONT_HEADLINE};font-size:{size}px;font-weight:{weight};line-height:1.4">'
            f'{esc(a.email.subject)}</a>')


def _meta(a: EmailAnalysis, thread_tag: bool = False) -> str:
    extra = " &nbsp;&middot;&nbsp; thread" if thread_tag and a.email.is_thread else ""
    return (f'<div style="color:{COLORS["textMuted"]};font-size:12px;margin-top:2px">{esc(a.email.sender)}'
            f' &nbsp;&middot;&nbsp; {esc(a.email.date)}{extra}</div>')


def _calendar(events: list[CalendarEvent]) -> str:
    rows = []
    for e in events:
        meet = (f' &nbsp;<a href="{esc(e.meet_link)}" style="color:{COLORS["accent"]};text-decoration:none;'
                f'font-size:12px">[Meet]</a>') if e.meet_link else ""
        rows.append(f'<tr><td style="color:{COLORS["textMuted"]};font-size:13px;padding:3px 12px 3px 0;'
                    f'white-space:nowrap;vertical-align:top">{esc(e.time_label)}</td>'
                    f'<td style="color:{COLORS["text"]};font-size:13px;padding:3px 0;vertical-align:top">'
                    f'{esc(e.title)}{meet}</td></tr>')
    return ('<div style="padding:0 4px">' + _headline("Today's Schedule")
            + '<table cellpadding="0" cellspacing="0" border="0" style="width:100%;margin-top:8px">'
            + "".join(rows) + "</table></div>")


def _summary_box(overview: str) -> str:
    return ('<div style="padding:0 4px">' + _headline("Overview")
            + f'<div style="color:{COLORS["text"]};font-size:14px;line-height:1.7;margin-top:8px">'
            + f"{esc(overview)}</div></div>")


def _action_card(a: EmailAnalysis) -> str:
    items = ""
    if a.action_items:
        items = '<div style="margin-top:8px">' + "".join(
            f'<div style="margin-bottom:3px;font-size:13px;color:{COLORS["text"]}">&rarr; {esc(i)}</div>'
            for i in a.action_items) + "</div>"
    reply = ""
    if a.proposed_reply:
        subject = a.email.subject if a.email.subject.lower().startswith("re:") else "Re: " + a.email.subject
        mailto = build_mailto_link(a.email.sender_email, subject, a.proposed_reply)
        reply = (f'<div style="margin-top:12px;padding-top:12px;border-top:1px solid {COLORS["border"]}">'
                 f'<div style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.5px;'
                 f'color:{COLORS["textMuted"]};margin-bottom:6px">Proposed Reply</div>'
                 f'<div style="background:{COLORS["replyBg"]};border-left:3px solid {COLORS["border"]};'
                 f'padding:10px 14px;font-size:13px;color:{COLORS["text"]};line-height:1.6;white-space:pre-wrap;'
                 f'word-wrap:break-word">{esc(a.proposed_reply)}</div><div style="margin-top:10px">'
                 f'<a href="{esc(mailto)}" style="display:inline-block;background:{COLORS["accent"]};color:#fff;'
                 f'text-decoration:none;font-size:12px;font-weight:500;padding:7px 16px;border-radius:4px">'
                 f'Reply in Gmail</a> &nbsp;<a href="{esc(a.email.gmail_url)}" style="display:inline-block;'
                 f'color:{COLORS["accent"]};text-decoration:none;font-size:12px;font-weight:500;padding:7px 16px;'
                 f'border:1px solid {COLORS["accent"]};border-radius:4px">Open Thread</a></div></div>')
    return (f'<div style="background:{COLORS["actionBg"]};border:1px solid {COLORS["actionBorder"]};'
            f'border-radius:6px;padding:16px 20px;margin:10px 0">{_subject_link(a, 16)}{_meta(a, True)}'
            f'<div style="color:{COLORS["text"]};font-size:14px;line-height:1.6;margin-top:8px">{esc(a.summary)}</div>'
            f"{items}{reply}</div>")


def _waiting_card(a: EmailAnalysis) -> str:
    who = (f'<div style="font-size:12px;color:{COLORS["accentLight"]};margin-top:6px">Waiting on '
           f'{esc(a.waiting_on)}</div>') if a.waiting_on else ""
    items = ""
    if a.action_items:
        items = '<div style="margin-top:6px">' + "".join(
            f'<div style="margin-bottom:3px;font-size:13px;color:{COLORS["text"]}">&bull; {esc(i)}</div>'
            for i in a.action_items) + "</div>"
    return (f'<div style="background:{COLORS["waitingBg"]};border:1px solid {COLORS["waitingBorder"]};'
            f'border-radius:6px;padding:12px 18px;margin:8px 0">{_subject_link(a, 15)}{_meta(a)}'
            f'<div style="color:{COLORS["text"]};font-size:14px;line-height:1.6;margin-top:8px">{esc(a.summary)}</div>'
            f"{items}{who}</div>")


def _fyi_card(a: EmailAnalysis) -> str:
    return (f'<div style="background:{COLORS["fyiBg"]};border:1px solid {COLORS["fyiBorder"]};border-radius:6px;'
            f'padding:12px 18px;margin:8px 0">{_subject_link(a, 15)}{_meta(a)}'
            f'<div style="color:{COLORS["text"]};font-size:13px;line-height:1.5;margin-top:6px">{esc(a.summary)}</div>'
            f'<div style="margin-top:6px"><a href="{esc(a.email.gmail_url)}" style="color:{COLORS["accent"]};'
            f'text-decoration:none;font-size:12px">Open in Gmail &rarr;</a></div></div>')


def _compact_row(a: EmailAnalysis) -> str:
    return (f'<div style="padding:6px 10px;border-bottom:1px solid {COLORS["border"]};font-size:13px">'
            f'<a href="{esc(a.email.gmail_url)}" style="color:{COLORS["text"]};text-decoration:none">'
            f'<span style="color:{COLORS["textMuted"]}">{esc(a.email.sender)}</span> &nbsp;&middot;&nbsp; '
            f"{esc(a.summary)}</a></div>")


def _group_headline(text: str) -> str:
    return (f'<div style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.5px;'
            f'color:{COLORS["textMuted"]};padding:10px 4px 4px;margin-top:4px">{esc(text)}</div>')


def _fyi_section(items: list[EmailAnalysis]) -> str:
    groups: dict[str, list[EmailAnalysis]] = {"finance": [], "team": [], "system": [], "other": []}
    for a in items:
        groups[a.fyi_category if a.fyi_category in groups else "other"].append(a)
    html = [_divider(), '<div style="padding-left:4px;margin-bottom:8px">', _headline(f"Worth Reading ({len(items)})"), "</div>"]
    compact = {"finance": True, "system": True, "team": False, "other": False}
    for key in ("finance", "team", "system", "other"):
        rows = groups[key]
        if not rows:
            continue
        if key != "other" or any(groups[k] for k in ("finance", "team", "system")):
            html.append(_group_headline(f"{key.capitalize()} ({len(rows)})"))
        html.extend(_compact_row(a) if compact[key] else _fyi_card(a) for a in rows)
    return "".join(html)


def _skip_line(skipped: list[EmailAnalysis]) -> str:
    reasons: dict[str, int] = {}
    for a in skipped:
        key = a.skip_reason if a.skip_reason in SKIP_LABELS else "other"
        reasons[key] = reasons.get(key, 0) + 1
    parts = [f"{reasons[r]} {SKIP_LABELS[r]}" for r in SKIP_ORDER if r in reasons]
    detail = f" ({', '.join(parts)})" if parts else ""
    n = len(skipped)
    return (_divider() + f'<div style="text-align:center;color:{COLORS["skipText"]};font-size:12px;padding:4px 0">'
            f"Skipped: {n} email{'s' if n != 1 else ''}{esc(detail)}</div>")


def _error_section(items: list[EmailAnalysis]) -> str:
    rows = "".join(
        f'<div style="background:{COLORS["errorBg"]};border-radius:6px;padding:8px 14px;margin:6px 0;font-size:13px">'
        f'<a href="{esc(a.email.gmail_url)}" style="color:{COLORS["headline"]};text-decoration:none">'
        f'{esc(a.email.subject)}</a> <span style="color:{COLORS["textMuted"]}">- {esc(a.email.sender)}</span>'
        f'<div style="color:#c5221f;font-size:12px;margin-top:2px">{esc(a.error_message or "analysis failed")}</div></div>'
        for a in items)
    return (_divider() + '<div style="padding-left:4px;margin-bottom:8px">'
            + _headline(f"Could Not Analyze ({len(items)})") + "</div>" + rows)


def build_briefing_html(data: BriefingInput) -> str:
    g = _group(data.analyses)
    n = len(data.analyses)
    header = (f'<div style="padding:28px 0 8px;text-align:center"><div style="font-family:{FONT_HEADLINE};'
              f'font-size:28px;font-weight:700;letter-spacing:3px;color:{COLORS["headline"]};text-transform:uppercase">'
              f'{esc(data.persona)}</div><div style="color:{COLORS["textMuted"]};font-size:13px;margin-top:4px;'
              f'letter-spacing:0.5px">{esc(data.today_label)} &nbsp;&middot;&nbsp; {n} email{"s" if n != 1 else ""}</div></div>')
    sections = [
        header, _divider(),
        (_calendar(data.events) + _divider()) if data.events else "",
        _summary_box(data.overview), data.augur_html, _divider(),
    ]
    if g["action"]:
        title = "Requires Your Attention (" + str(len(g["action"])) + ")"
        sections.append(_divider() + f'<div style="border-left:3px solid {COLORS["actionBorder"]};padding-left:16px;'
                        f'margin-bottom:8px">{_headline(title)}</div>'
                        + "".join(_action_card(a) for a in g["action"]))
    if g["waiting"]:
        sections.append(_divider() + '<div style="padding-left:4px;margin-bottom:8px">'
                        + _headline(f"Waiting on Others ({len(g['waiting'])})") + "</div>"
                        + "".join(_waiting_card(a) for a in g["waiting"]))
    if g["fyi"]:
        sections.append(_fyi_section(g["fyi"]))
    if g["skip"]:
        sections.append(_skip_line(g["skip"]))
    if g["error"]:
        sections.append(_error_section(g["error"]))
    sections.append(f'<div style="text-align:center;color:{COLORS["textMuted"]};font-size:11px;padding:20px 0 10px;'
                    f'font-family:{FONT_HEADLINE};letter-spacing:0.5px">{esc(data.persona)} &nbsp;&middot;&nbsp; '
                    f"Powered by {esc(data.provider)}</div>")
    content = "".join(sections)
    return ('<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1"></head>'
            f'<body style="margin:0;padding:0;background:{COLORS["bg"]};font-family:{FONT_BODY}">'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{COLORS["bg"]}">'
            '<tr><td align="center" style="padding:20px 10px"><table width="800" cellpadding="0" cellspacing="0" '
            'border="0" style="max-width:800px;width:100%"><tr><td>' + content
            + "</td></tr></table></td></tr></table></body></html>")


def build_briefing_plain_text(data: BriefingInput) -> str:
    g = _group(data.analyses)
    lines = [f"Morning Briefing - {data.today_label}", "=" * 42, ""]
    if data.events:
        lines += ["TODAY'S SCHEDULE", "-" * 42] + [f"{e.time_label}  {e.title}" for e in data.events] + [""]
    lines += ["OVERVIEW", data.overview, ""]

    def block(title: str, items: list[EmailAnalysis], bullet: str, waiting: bool = False) -> None:
        if not items:
            return
        lines.extend([f"{title} ({len(items)})", "-" * 42])
        for a in items:
            lines.extend(["", a.email.subject, f"{a.email.sender} · {a.email.date}", a.summary])
            lines.extend(f"{bullet} {i}" for i in a.action_items)
            if a.proposed_reply:
                lines.extend(["", "Proposed reply:", a.proposed_reply])
            if waiting and a.waiting_on:
                lines.append(f"Waiting on {a.waiting_on}")
            lines.append(a.email.gmail_url)
        lines.append("")

    block("REQUIRES YOUR ATTENTION", g["action"], "->")
    block("WAITING ON OTHERS", g["waiting"], "•", waiting=True)
    if g["fyi"]:
        lines += [f"WORTH READING ({len(g['fyi'])})", "-" * 42] + [f"{a.email.sender}: {a.summary}" for a in g["fyi"]] + [""]
    if g["skip"]:
        lines += [f"Skipped: {len(g['skip'])} emails (newsletters, promos, notifications)", ""]
    if g["error"]:
        lines += [f"COULD NOT ANALYZE ({len(g['error'])})"] + [f"{a.email.subject} - {a.error_message or 'failed'}" for a in g["error"]] + [""]
    lines.append(f"- {data.persona}")
    return "\n".join(lines)
