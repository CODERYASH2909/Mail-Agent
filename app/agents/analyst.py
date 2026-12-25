"""Analyst agent: classifies and summarises one email (one LLM call)."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from app.agents.prompts import build_analysis_prompt, system_prompt
from app.domain import (CATEGORIES, FYI_CATEGORIES, OWNERS, SKIP_REASONS, EmailAnalysis, EmailData, SentItem)
from app.llm.client import LLMClient
from app.utils import extract_display_name, extract_email_address, safe_json_parse, truncate

log = logging.getLogger(__name__)


def infer_waiting_on(email: EmailData) -> Optional[str]:
    """Fallback for who we are waiting on when the model named nobody."""
    if email.recipient_role == "sent" and email.to_recipients:
        first = email.to_recipients.split(",")[0]
        return extract_display_name(first) or extract_email_address(first) or None
    return email.sender or None


def _failed(email: EmailData, message: str) -> EmailAnalysis:
    return EmailAnalysis(email=email, category="skip", summary=f"Could not analyze: {message}",
                         skip_reason="error", error=True, error_message=message)


def _clean_items(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [truncate(str(i).strip(), 300) for i in raw if str(i).strip()][:8]


def normalize_analysis(email: EmailData, parsed: dict) -> EmailAnalysis:
    """Validate/coerce model output and apply the deterministic ownership rules."""
    category = parsed.get("category")
    category = category if category in CATEGORIES else "fyi"
    fyi = parsed.get("fyiCategory")
    fyi = fyi if fyi in FYI_CATEGORIES else "other"
    owner = parsed.get("owner")
    owner = owner if owner in OWNERS else "unclear"
    skip_reason = parsed.get("skipReason")
    skip_reason = skip_reason if skip_reason in SKIP_REASONS else None

    # The user wrote the latest message to other people: whatever it asks for, they do not owe it.
    # The header is hard evidence, so this is not left to the model.
    if email.recipient_role == "sent":
        owner = "someone_else"
    delegated = owner == "someone_else"

    reply = parsed.get("proposedReply")
    reply = truncate(str(reply).strip(), 1500) if isinstance(reply, str) and reply.strip() else None
    waiting = parsed.get("waitingOn")
    waiting = str(waiting).strip() if isinstance(waiting, str) and waiting.strip() else None

    return EmailAnalysis(
        email=email,
        category=category,
        summary=truncate(str(parsed.get("summary") or "").strip(), 600),
        action_items=_clean_items(parsed.get("actionItems")) if category == "action" or delegated else [],
        proposed_reply=reply if category == "action" and not delegated else None,
        skip_reason=skip_reason if category == "skip" else None,
        fyi_category=fyi,
        owner=owner,
        waiting_on=(waiting or infer_waiting_on(email)) if delegated else None,
    )


def analyze_email(llm: LLMClient, email: EmailData, sent: list[SentItem], persona: str = "Mail Agent",
                  strict: bool = False) -> EmailAnalysis:
    prompt = build_analysis_prompt(email, sent, strict=strict)
    try:
        text = llm.complete(prompt, system=system_prompt(persona), max_tokens=1024,
                            temperature=0.0 if strict else 0.3, json_mode=True)
    except Exception as exc:  # network/API failure must not abort the whole run
        log.warning("AI call failed for %s: %s", email.sender_email, exc)
        return _failed(email, str(exc)[:200])
    parsed = safe_json_parse(text)
    if parsed is None:
        log.warning("Unparseable model output: %s", truncate(text, 200))
        return _failed(email, "unparseable model response")
    return normalize_analysis(email, parsed)


def analyze_many(llm: LLMClient, emails: list[EmailData], sent: list[SentItem], persona: str, max_workers: int,
                 strict: bool = False, on_done: Optional[Callable[[int, int], None]] = None) -> list[EmailAnalysis]:
    """Analyse emails concurrently (bounded by the shared rate limiter), preserving input order."""
    if not emails:
        return []
    results: list[Optional[EmailAnalysis]] = [None] * len(emails)
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(emails)))) as pool:
        futures = {pool.submit(analyze_email, llm, e, sent, persona, strict): i for i, e in enumerate(emails)}
        for fut in futures:
            idx = futures[fut]
            results[idx] = fut.result()
            done += 1
            if on_done:
                on_done(done, len(emails))
    return [r for r in results if r is not None]
