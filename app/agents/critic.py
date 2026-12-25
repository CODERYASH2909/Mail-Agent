"""Critic agent: rule-based quality review of the assembled briefing (no LLM call).

It repairs what it safely can in place and reports what needs another attempt, which the graph
turns into a feedback loop (see ``graph.py``).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.summarizer import fallback_overview
from app.domain import EmailAnalysis


@dataclass
class Review:
    issues: list[str] = field(default_factory=list)
    retry_thread_ids: list[str] = field(default_factory=list)
    overview_bad: bool = False

    @property
    def needs_repair(self) -> bool:
        return bool(self.retry_thread_ids) or self.overview_bad


def overview_is_bad(overview: str) -> bool:
    return not overview or len(overview.strip()) < 10 or '"category"' in overview


def review_briefing(overview: str, analyses: list[EmailAnalysis]) -> Review:
    review = Review()
    if overview_is_bad(overview):
        review.overview_bad = True
        review.issues.append("overview is missing, too short or contains raw JSON")

    for a in analyses:
        label = f"'{a.email.subject}'"
        if a.error and a.source == "llm":
            review.retry_thread_ids.append(a.email.thread_id)
            review.issues.append(f"analysis failed for {label}: {a.error_message or 'unknown error'}")
            continue
        if '"category"' in (a.summary or ""):
            review.issues.append(f"raw JSON leaked into the summary of {label}")
            a.summary = "Analysis produced malformed output"
            a.category, a.skip_reason, a.error, a.error_message = "skip", "error", True, "malformed output"
            review.retry_thread_ids.append(a.email.thread_id)
            continue
        if "```" in (a.summary or ""):
            review.issues.append(f"code fences removed from the summary of {label}")
            a.summary = a.summary.replace("```json", "").replace("```", "").strip()
        if a.proposed_reply and '"category"' in a.proposed_reply:
            a.proposed_reply = None
        # Ownership coherence: a delegated item has no reply for the user to send,
        # and a self-owned item must not claim we are waiting on anyone.
        if a.owner == "someone_else":
            a.proposed_reply = None
        else:
            a.waiting_on = None
    return review


def finalize_overview(overview: str, analyses: list[EmailAnalysis]) -> str:
    """Last resort once repair attempts are exhausted."""
    return fallback_overview(analyses) if overview_is_bad(overview) else overview
