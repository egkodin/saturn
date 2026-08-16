import enum
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, Enum as SAEnum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


class AccountType(str, enum.Enum):
    human = "human"
    ai = "ai"
    dao = "dao"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("reputation >= 0", name="ck_users_reputation_nonnegative"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(100))
    bio: Mapped[Optional[str]] = mapped_column(Text)
    avatar_media_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("media_objects.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )
    account_type: Mapped[AccountType] = mapped_column(
        SAEnum(AccountType), default=AccountType.human, nullable=False
    )

    reputation: Mapped[int] = mapped_column(Integer, default=0)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    posts: Mapped[List["Post"]] = relationship(
        "Post",
        back_populates="author",
        foreign_keys="Post.author_id",
        lazy="select",
    )
    sent_messages: Mapped[List["Message"]] = relationship(
        "Message", back_populates="sender", foreign_keys="Message.sender_id", lazy="select"
    )
    collab_sessions: Mapped[List["CollabSessionParticipant"]] = relationship(
        "CollabSessionParticipant", back_populates="user", lazy="select"
    )
    notifications: Mapped[List["Notification"]] = relationship(
        "Notification",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="select",
    )
    media_objects: Mapped[List["MediaObject"]] = relationship(
        "MediaObject",
        back_populates="owner",
        foreign_keys="MediaObject.owner_id",
        lazy="select",
    )
    avatar_media: Mapped[Optional["MediaObject"]] = relationship(
        "MediaObject",
        foreign_keys=[avatar_media_id],
        post_update=True,
    )

    def __repr__(self):
        return f"<User {self.username} [{self.account_type}]>"
