"""Inference wrapper used by the triage agent."""
from __future__ import annotations

from typing import Optional

import torch

from app.domain import EmailData
from app.ml.features import LABELS, build_feature_text, token_ids
from app.ml.model import TriageNet, load_checkpoint

# E-mails the model must never auto-skip, regardless of confidence.
_NEVER_SKIP_ROLES = {"sent", "self"}


class LocalTriage:
    """Auto-skips only e-mails the model is very sure are skippable.

    A prediction is used only if (a) the checkpoint passed its held-out precision check,
    (b) the predicted class is "skip", (c) confidence >= max(model threshold, user threshold), and
    (d) no hard guard applies (priority sender, or user-authored mail).
    """

    def __init__(self, model: TriageNet, skip_threshold: float, auto_skip_safe: bool, user_threshold: float,
                 priority_contacts: list[str]) -> None:
        self.model = model.eval()
        self.threshold = max(skip_threshold, user_threshold)
        self.safe = auto_skip_safe
        self.priority = [p.lower() for p in priority_contacts]

    @classmethod
    def from_blob(cls, blob: bytes, user_threshold: float, priority_contacts: list[str]) -> "LocalTriage":
        model, extra = load_checkpoint(blob)
        return cls(model, float(extra.get("skip_threshold", 1.0)), bool(extra.get("auto_skip_safe", False)),
                   user_threshold, priority_contacts)

    def _is_priority(self, email: EmailData) -> bool:
        sender = email.sender_email.lower()
        return any(sender == p or (p.startswith("@") and sender.endswith(p)) for p in self.priority)

    @torch.no_grad()
    def predict(self, email: EmailData) -> tuple[str, float]:
        ids = torch.tensor(token_ids(build_feature_text(email)), dtype=torch.long)
        probs = torch.softmax(self.model(ids, torch.tensor([0], dtype=torch.long)), dim=1)[0]
        idx = int(probs.argmax())
        return LABELS[idx], float(probs[idx])

    def decide(self, email: EmailData) -> Optional[tuple[str, float]]:
        if not self.safe or email.recipient_role in _NEVER_SKIP_ROLES or self._is_priority(email):
            return None
        label, conf = self.predict(email)
        if label == "skip" and conf >= self.threshold:
            return label, conf
        return None
