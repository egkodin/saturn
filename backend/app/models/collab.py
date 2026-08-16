from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import settings
from app.db.database import Base


class CollabSession(Base):
    __tablename__ = "collab_sessions"
    __table_args__ = (
        CheckConstraint("revision >= 0", name="ck_collab_sessions_revision_nonnegative"),
        CheckConstraint("length(content) <= 20000", name="ck_collab_sessions_content_length"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[Optional[str]] = mapped_column(String(300), default="Untitled")
    content: Mapped[str] = mapped_column(Text, default="")
    revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    ai_model: Mapped[str] = mapped_column(String(100), default=settings.AI_MODEL)
    human_chars: Mapped[int] = mapped_column(Integer, default=0)
    ai_chars: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    owner: Mapped["User"] = relationship("User", foreign_keys=[owner_id])
    participants: Mapped[list["CollabSessionParticipant"]] = relationship(
        "CollabSessionParticipant",
        back_populates="session",
        cascade="all, delete-orphan",
    )
    history: Mapped[list["CollabMessage"]] = relationship(
        "CollabMessage",
        back_populates="session",
        order_by="CollabMessage.created_at",
        cascade="all, delete-orphan",
    )
    versions: Mapped[list["CollabDocumentVersion"]] = relationship(
        "CollabDocumentVersion",
        back_populates="session",
        order_by="desc(CollabDocumentVersion.created_at)",
        cascade="all, delete-orphan",
    )


class CollabSessionParticipant(Base):
    __tablename__ = "collab_participants"
    __table_args__ = (
        UniqueConstraint("session_id", "user_id", name="uq_collab_participants_session_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("collab_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    session: Mapped["CollabSession"] = relationship("CollabSession", back_populates="participants")
    user: Mapped["User"] = relationship("User", back_populates="collab_sessions")


class CollabMessage(Base):
    __tablename__ = "collab_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant', 'system')", name="ck_collab_messages_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("collab_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    session: Mapped["CollabSession"] = relationship("CollabSession", back_populates="history")


class CollabDocumentVersion(Base):
    __tablename__ = "collab_document_versions"
    __table_args__ = (
        CheckConstraint(
            "source IN ('manual', 'autosave', 'ai', 'rollback')",
            name="ck_collab_versions_source",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("collab_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[Optional[str]] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(20), default="manual")
    summary: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    session: Mapped["CollabSession"] = relationship("CollabSession", back_populates="versions")
