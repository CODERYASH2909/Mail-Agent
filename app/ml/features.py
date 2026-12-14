"""Feature extraction for the local triage model (hashed bag of tokens, no vocabulary file needed)."""
from __future__ import annotations

import re
import zlib

from app.domain import EmailData

NUM_BUCKETS = 1 << 14  # 16,384 hash buckets
MAX_TOKENS = 256
LABELS = ("action", "fyi", "skip")
LABEL_TO_ID = {name: i for i, name in enumerate(LABELS)}

_WORD = re.compile(r"\w{2,}", re.UNICODE)


def _words(text: str, limit: int) -> list[str]:
    return _WORD.findall(text.lower())[:limit]


def build_feature_text(email: EmailData) -> str:
    """Whitespace-separated tokens: metadata tags + subject words (``s:``) + first body words.

    This string is what gets stored for training, instead of the raw e-mail body.
    """
    domain = email.sender_email.rsplit("@", 1)[-1] if "@" in email.sender_email else email.sender_email
    toks = [f"sd:{domain}", f"se:{email.sender_email}", f"role:{email.recipient_role}",
            f"unsub:{int(email.has_unsubscribe)}", f"thread:{int(email.is_thread)}"]
    toks += [f"s:{w}" for w in _words(email.subject, 24)]
    toks += _words(email.body[:600], 90)
    return " ".join(toks)


def token_ids(feature_text: str) -> list[int]:
    """Stable hash of each token into [0, NUM_BUCKETS). crc32 is deterministic across processes."""
    return [zlib.crc32(t.encode("utf-8")) % NUM_BUCKETS for t in feature_text.split()[:MAX_TOKENS]]
