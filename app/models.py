"""ORM models. See README "Database Design" for the ER diagram."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    google_sub: Mapped[str] = mapped_column(String(64), default="")
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    encrypted_credentials: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Epoch seconds of the start of the last successful full run (the "watermark")
    last_run_epoch: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    settings: Mapped["UserSettings"] = relationship(back_populates="user", uselist=False, cascade="all, delete-orphan")
    runs: Mapped[list["Run"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    triage_models: Mapped[list["TriageModel"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class UserSettings(Base):
    __tablename__ = "user_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(16), default="gemini")
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    encrypted_api_keys: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Fernet(JSON{provider: key})
    hours_back: Mapped[int] = mapped_column(Integer, default=20)
    max_lookback_hours: Mapped[int] = mapped_column(Integer, default=96)
    max_emails: Mapped[int] = mapped_column(Integer, default=40)
    max_body_chars: Mapped[int] = mapped_column(Integer, default=2000)
    sent_context_days: Mapped[int] = mapped_column(Integer, default=5)
    sent_context_max: Mapped[int] = mapped_column(Integer, default=40)
    briefing_hour: Mapped[int] = mapped_column(Integer, default=7)
    persona_name: Mapped[str] = mapped_column(String(64), default="Mail Agent")
    priority_contacts: Mapped[list] = mapped_column(JSON, default=list)
    gmail_search: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    encrypted_augur_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    schedule_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    max_workers: Mapped[int] = mapped_column(Integer, default=4)
    requests_per_minute: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    collect_training_data: Mapped[bool] = mapped_column(Boolean, default=False)
    use_local_triage: Mapped[bool] = mapped_column(Boolean, default=False)
    local_triage_threshold: Mapped[float] = mapped_column(Float, default=0.97)

    user: Mapped[User] = relationship(back_populates="settings")


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(16), default="full")  # full | test | preview
    trigger: Mapped[str] = mapped_column(String(16), default="manual")  # manual | schedule
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued|running|succeeded|failed
    provider: Mapped[str] = mapped_column(String(16), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    window_label: Mapped[str] = mapped_column(String(255), default="")
    emails_fetched: Mapped[int] = mapped_column(Integer, default=0)
    emails_analyzed: Mapped[int] = mapped_column(Integer, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    local_skips: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    repair_rounds: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    events: Mapped[list] = mapped_column(JSON, default=list)  # agent trace shown live in the UI
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="runs")
    analyses: Mapped[list["EmailAnalysisRow"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    briefing: Mapped[Optional["Briefing"]] = relationship(back_populates="run", uselist=False, cascade="all, delete-orphan")


class EmailAnalysisRow(Base):
    __tablename__ = "email_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str] = mapped_column(String(512), default="")
    sender: Mapped[str] = mapped_column(String(320), default="")
    sender_email: Mapped[str] = mapped_column(String(320), default="")
    email_date: Mapped[str] = mapped_column(String(64), default="")
    gmail_url: Mapped[str] = mapped_column(String(512), default="")
    category: Mapped[str] = mapped_column(String(16))
    owner: Mapped[str] = mapped_column(String(16), default="unclear")
    fyi_category: Mapped[str] = mapped_column(String(16), default="other")
    summary: Mapped[str] = mapped_column(Text, default="")
    action_items: Mapped[list] = mapped_column(JSON, default=list)
    proposed_reply: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    skip_reason: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    waiting_on: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)
    error: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(16), default="llm")  # llm | local_model
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Tokenised features for the local classifier; only stored when collect_training_data is on
    feature_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    run: Mapped[Run] = relationship(back_populates="analyses")


class Briefing(Base):
    __tablename__ = "briefings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), unique=True)
    overview: Mapped[str] = mapped_column(Text, default="")
    html: Mapped[str] = mapped_column(Text, default="")
    plain_text: Mapped[str] = mapped_column(Text, default="")
    sent: Mapped[bool] = mapped_column(Boolean, default=False)
    gmail_message_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[Run] = relationship(back_populates="briefing")


class TriageModel(Base):
    """A trained PyTorch triage checkpoint (stored in the DB so it survives stateless hosts)."""

    __tablename__ = "triage_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    checkpoint: Mapped[bytes] = mapped_column(LargeBinary)
    n_train: Mapped[int] = mapped_column(Integer, default=0)
    n_val: Mapped[int] = mapped_column(Integer, default=0)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    auto_skip_safe: Mapped[bool] = mapped_column(Boolean, default=False)
    skip_threshold: Mapped[float] = mapped_column(Float, default=1.0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    user: Mapped[User] = relationship(back_populates="triage_models")
