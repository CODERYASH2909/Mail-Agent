"""The LangGraph workflow that orchestrates Mail Agent's agents.

    collector -> triage -> analyst -> summarizer -> critic --(issues & budget left)--> repair -> critic
                    \\                                  \\--(ok / budget spent)--> deliver -> END
                     \\--(empty inbox)------------------------------------------------^
"""
from __future__ import annotations

import logging
import operator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Annotated, Callable, Optional, TypedDict
from zoneinfo import ZoneInfo

import httpx
from langgraph.graph import END, START, StateGraph

from app.agents.analyst import analyze_many
from app.agents.critic import Review, finalize_overview, review_briefing
from app.agents.summarizer import count_buckets, generate_overview
from app.agents.window import compute_scan_window, fixed_window
from app.briefing import augur
from app.briefing.render import (COLORS, BriefingInput, augur_headline, build_briefing_html,
                                 build_briefing_plain_text, divider)
from app.domain import CalendarEvent, EmailAnalysis, EmailData, ScanWindow, SentItem
from app.llm.client import LLMClient
from app.ml.features import build_feature_text  # noqa: F401  (re-exported for the runner)
from app.ports import CalendarPort, MailPort, TriagePort
from app.utils import fmt_today

log = logging.getLogger(__name__)

TEST_HOURS = 4
TEST_MAX_EMAILS = 5
SKIPPED_LABEL = "Mail Agent/Skipped"


@dataclass
class RunSettings:
    """Immutable snapshot of everything a run needs to know about the user's preferences."""

    mode: str  # full | test | preview
    persona: str
    provider: str
    tz: ZoneInfo
    hours_back: int = 20
    max_lookback_hours: int = 96
    max_emails: int = 40
    sent_context_days: int = 5
    sent_context_max: int = 40
    priority_contacts: list[str] = field(default_factory=list)
    gmail_search: Optional[str] = None
    max_workers: int = 4
    augur_status_url: str = ""
    last_run_epoch: Optional[int] = None
    max_repairs: int = 1


@dataclass
class GraphDeps:
    settings: RunSettings
    mail: MailPort
    calendar: CalendarPort
    llm: LLMClient
    triage: Optional[TriagePort] = None
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    augur_http: Optional[httpx.Client] = None


class BriefingState(TypedDict, total=False):
    run_epoch: int
    window: ScanWindow
    emails: list[EmailData]
    events: list[CalendarEvent]
    sent: list[SentItem]
    local: dict[str, EmailAnalysis]
    pending: list[EmailData]
    analyses: list[EmailAnalysis]
    overview: str
    review: Review
    repair_attempts: int
    html: str
    plain: str
    subject: str
    message_id: str
    sent_ok: bool
    labelled: int
    trace: Annotated[list[str], operator.add]


def is_priority(sender_email: str, contacts: list[str]) -> bool:
    """Exact address match, or ``@domain.com`` entries matching a whole domain."""
    s = sender_email.lower()
    return any(s == c or (c.startswith("@") and s.endswith(c)) for c in (x.lower() for x in contacts))


def build_graph(deps: GraphDeps):
    cfg = deps.settings

    # ------------------------------------------------------------------ collector agent
    def collector(state: BriefingState) -> BriefingState:
        now = deps.now()
        run_epoch = int(now.timestamp())
        if cfg.mode == "full":
            window = compute_scan_window(cfg.last_run_epoch, run_epoch, cfg.hours_back, cfg.max_lookback_hours, cfg.tz)
            limit = cfg.max_emails
        else:
            window, limit = fixed_window(run_epoch, TEST_HOURS), TEST_MAX_EMAILS
        base_query = f"after:{window.since_epoch} in:inbox"
        query = f"{base_query} {cfg.gmail_search}".strip() if cfg.gmail_search else base_query
        emails = deps.mail.search_threads(query, limit)

        me, persona = deps.mail.user_email.lower(), cfg.persona.lower()
        kept = [e for e in emails if not (e.sender_email == me and persona in e.subject.lower())]
        dropped = len(emails) - len(kept)
        kept.sort(key=lambda e: 0 if is_priority(e.sender_email, cfg.priority_contacts) else 1)  # stable

        events = deps.calendar.today_events(now)
        sent = deps.mail.fetch_sent_context(cfg.sent_context_days, cfg.sent_context_max)
        update: BriefingState = {
            "run_epoch": run_epoch, "window": window, "emails": kept, "events": events, "sent": sent,
            "analyses": [], "repair_attempts": 0,
            "trace": [f"collector: scanning {window.label}; fetched {len(emails)} threads"
                      + (f", ignored {dropped} of Mail Agent's own briefings" if dropped else "")
                      + f"; {len(events)} calendar events; {len(sent)} sent-mail snippets"],
        }
        if not kept:
            other = deps.mail.count_threads(base_query + " -category:primary", 100)
            update["overview"] = (
                f"Nothing important. {other} other email{'s' if other != 1 else ''} arrived (promotions, "
                "notifications) - nothing that needs you." if other > 0 else f"Inbox is clear. Nothing new {window.label}.")
            update["trace"].append("collector: nothing to analyse")
        return update

    def after_collector(state: BriefingState) -> str:
        return "triage" if state["emails"] else "deliver"

    # ------------------------------------------------------------------ triage agent (PyTorch)
    def triage(state: BriefingState) -> BriefingState:
        local: dict[str, EmailAnalysis] = {}
        pending: list[EmailData] = []
        for e in state["emails"]:
            verdict = deps.triage.decide(e) if deps.triage else None
            if verdict:
                label, conf = verdict
                local[e.thread_id] = EmailAnalysis(
                    email=e, category=label, summary=f"Filtered locally ({conf:.0%} confident it can be skipped)",
                    skip_reason="filtered", source="local_model", confidence=conf)
            else:
                pending.append(e)
        note = ("local model inactive" if not deps.triage
                else f"local model skipped {len(local)} of {len(state['emails'])} emails")
        return {"local": local, "pending": pending, "trace": [f"triage: {note}; {len(pending)} go to the LLM"]}

    # ------------------------------------------------------------------ analyst agent
    def analyst(state: BriefingState) -> BriefingState:
        results = analyze_many(deps.llm, state["pending"], state["sent"], cfg.persona, cfg.max_workers)
        by_id = {a.email.thread_id: a for a in results}
        by_id.update(state["local"])
        ordered = [by_id[e.thread_id] for e in state["emails"]]
        failed = sum(1 for a in ordered if a.error)
        return {"analyses": ordered,
                "trace": [f"analyst: {len(results)} emails analysed by {deps.llm.provider}/{deps.llm.model}"
                          + (f", {failed} failed" if failed else "")]}

    # ------------------------------------------------------------------ summariser agent
    def summarizer(state: BriefingState) -> BriefingState:
        overview = generate_overview(deps.llm, state["analyses"], state["events"], state["sent"], cfg.persona)
        return {"overview": overview, "trace": ["summarizer: wrote the executive overview"]}

    # ------------------------------------------------------------------ critic agent
    def critic(state: BriefingState) -> BriefingState:
        review = review_briefing(state["overview"], state["analyses"])
        msg = "critic: no issues found" if not review.issues else "critic: " + "; ".join(review.issues[:4])
        return {"review": review, "trace": [msg]}

    def after_critic(state: BriefingState) -> str:
        if state["review"].needs_repair and state["repair_attempts"] < cfg.max_repairs:
            return "repair"
        return "deliver"

    # ------------------------------------------------------------------ repair (feedback loop)
    def repair(state: BriefingState) -> BriefingState:
        review = state["review"]
        retry = set(review.retry_thread_ids)
        targets = [a.email for a in state["analyses"] if a.email.thread_id in retry]
        redone = {a.email.thread_id: a for a in
                  analyze_many(deps.llm, targets, state["sent"], cfg.persona, cfg.max_workers, strict=True)}
        analyses = [redone.get(a.email.thread_id, a) for a in state["analyses"]]
        fixed = sum(1 for a in redone.values() if not a.error)
        update: BriefingState = {"analyses": analyses, "repair_attempts": state["repair_attempts"] + 1}
        overview = state["overview"]
        if redone or review.overview_bad:
            overview = generate_overview(deps.llm, analyses, state["events"], state["sent"], cfg.persona)
        update["overview"] = overview
        update["trace"] = [f"repair: re-analysed {len(targets)} emails ({fixed} fixed) and refreshed the overview"]
        return update

    # ------------------------------------------------------------------ delivery agent
    def deliver(state: BriefingState) -> BriefingState:
        analyses = state.get("analyses", [])
        overview = finalize_overview(state.get("overview", ""), analyses)
        local_now = deps.now().astimezone(cfg.tz)
        augur_html = augur.build_augur_section(cfg.augur_status_url, COLORS, augur_headline, divider(),
                                               deps.augur_http)
        data = BriefingInput(persona=cfg.persona, provider=cfg.provider, today_label=fmt_today(local_now),
                             overview=overview, analyses=analyses, events=state.get("events", []),
                             augur_html=augur_html)
        html, plain = build_briefing_html(data), build_briefing_plain_text(data)
        subject = f"{cfg.persona} — {data.today_label}"
        update: BriefingState = {"overview": overview, "html": html, "plain": plain, "subject": subject,
                                 "message_id": "", "sent_ok": False, "labelled": 0}
        if cfg.mode == "preview":
            update["trace"] = ["deliver: rendered preview (nothing sent, nothing labelled)"]
            return update
        skip_ids = [a.email.thread_id for a in analyses if a.bucket == "skip"]
        try:
            update["labelled"] = deps.mail.add_label(SKIPPED_LABEL, skip_ids)
        except Exception as exc:  # labelling is cosmetic and must never block delivery
            log.warning("Labelling failed: %s", exc)
        update["message_id"] = deps.mail.send_briefing(subject, plain, html, cfg.persona)
        update["sent_ok"] = True
        c = count_buckets(analyses)
        update["trace"] = [f"deliver: briefing e-mailed ({c['action']} action, {c['waiting']} waiting, "
                           f"{c['fyi']} FYI, {c['skip']} skipped, {c['error']} failed)"]
        return update

    graph = StateGraph(BriefingState)
    for name, fn in [("collector", collector), ("triage", triage), ("analyst", analyst), ("summarizer", summarizer),
                     ("critic", critic), ("repair", repair), ("deliver", deliver)]:
        graph.add_node(name, fn)
    graph.add_edge(START, "collector")
    graph.add_conditional_edges("collector", after_collector, {"triage": "triage", "deliver": "deliver"})
    graph.add_edge("triage", "analyst")
    graph.add_edge("analyst", "summarizer")
    graph.add_edge("summarizer", "critic")
    graph.add_conditional_edges("critic", after_critic, {"repair": "repair", "deliver": "deliver"})
    graph.add_edge("repair", "critic")
    graph.add_edge("deliver", END)
    return graph.compile()
