"""Training and loading of the local PyTorch triage model."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ml.trainer import Example, TrainResult, train_triage
from app.ml.triage import LocalTriage
from app.models import EmailAnalysisRow, Run, TriageModel, User, UserSettings


def collect_examples(session: Session, user_id: int) -> list[Example]:
    """Labelled data = LLM judgements whose tokenised features were stored (opt-in)."""
    stmt = (select(EmailAnalysisRow.feature_text, EmailAnalysisRow.category)
            .join(Run, Run.id == EmailAnalysisRow.run_id)
            .where(Run.user_id == user_id, EmailAnalysisRow.source == "llm", EmailAnalysisRow.error.is_(False),
                   EmailAnalysisRow.feature_text.is_not(None)))
    seen: set[tuple[str, str]] = set()
    out: list[Example] = []
    for text, label in session.execute(stmt):
        if text and (text, label) not in seen:
            seen.add((text, label))
            out.append(Example(text, label))
    return out


def train_for_user(session: Session, user_id: int, **kwargs) -> tuple[TriageModel, TrainResult]:
    result = train_triage(collect_examples(session, user_id), **kwargs)
    for old in session.scalars(select(TriageModel).where(TriageModel.user_id == user_id, TriageModel.active.is_(True))):
        old.active = False
    model = TriageModel(user_id=user_id, checkpoint=result.checkpoint, n_train=result.n_train, n_val=result.n_val,
                        metrics=result.metrics, auto_skip_safe=result.auto_skip_safe,
                        skip_threshold=result.skip_threshold, active=True)
    session.add(model)
    session.flush()
    return model, result


def active_model(session: Session, user_id: int) -> Optional[TriageModel]:
    return session.scalars(select(TriageModel).where(TriageModel.user_id == user_id, TriageModel.active.is_(True))
                           .order_by(TriageModel.id.desc())).first()


def load_triage(session: Session, user: User, row: UserSettings) -> Optional[LocalTriage]:
    """Returns the local triage runtime if the user enabled it and a safe model exists."""
    if not row.use_local_triage:
        return None
    model = active_model(session, user.id)
    if model is None or not model.auto_skip_safe:
        return None
    return LocalTriage.from_blob(model.checkpoint, row.local_triage_threshold, list(row.priority_contacts or []))


def status(session: Session, user_id: int, row: UserSettings) -> dict:
    n_examples = len(collect_examples(session, user_id))
    model = active_model(session, user_id)
    info = None
    if model:
        info = {"id": model.id, "trained_at": model.created_at.isoformat(), "n_train": model.n_train,
                "n_val": model.n_val, "auto_skip_safe": model.auto_skip_safe,
                "skip_threshold": model.skip_threshold, "metrics": model.metrics}
    return {"examples": n_examples, "min_examples": 150, "collecting": row.collect_training_data,
            "enabled": row.use_local_triage, "model": info}
