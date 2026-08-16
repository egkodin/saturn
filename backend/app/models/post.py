from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (
        CheckConstraint(
            "(human_contribution IS NULL AND ai_contribution IS NULL) OR "
            "(human_contribution BETWEEN 0 AND 100 AND ai_contribution BETWEEN 0 AND 100 "
            "AND human_contribution + ai_contribution = 100)",
            name="ck_posts_contribution_percentages",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    author_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(300))
    image_media_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("media_objects.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )

    # AI contribution metadata
    ai_assisted: Mapped[bool] = mapped_column(Boolean, default=False)
    human_contribution: Mapped[Optional[int]] = mapped_column(Integer)
    ai_contribution: Mapped[Optional[int]] = mapped_column(Integer)
    ai_model: Mapped[Optional[str]] = mapped_column(String(100))

    is_published: Mapped[bool] = mapped_column(Boolean, default=True)
    moderation_reason: Mapped[Optional[str]] = mapped_column(Text)
    moderated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    moderated_by_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    author: Mapped["User"] = relationship("User", back_populates="posts", foreign_keys=[author_id])
    comments: Mapped[List["Comment"]] = relationship(
        "Comment",
        back_populates="post",
        lazy="select",
        cascade="all, delete-orphan",
    )
    post_likes: Mapped[List["PostLike"]] = relationship(
        "PostLike",
        back_populates="post",
        lazy="select",
        cascade="all, delete-orphan",
    )
    image_media: Mapped[Optional["MediaObject"]] = relationship("MediaObject")


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    post_id: Mapped[int] = mapped_column(Integer, ForeignKey("posts.id", ondelete="CASCADE"), nullable=False)
    author_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    moderation_reason: Mapped[Optional[str]] = mapped_column(Text)
    moderated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    moderated_by_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    post: Mapped["Post"] = relationship("Post", back_populates="comments")
    author: Mapped["User"] = relationship("User", foreign_keys=[author_id])


class PostLike(Base):
    __tablename__ = "post_likes"
    __table_args__ = (UniqueConstraint("post_id", "user_id", name="uq_post_likes_post_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(Integer, ForeignKey("posts.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    post: Mapped["Post"] = relationship("Post", back_populates="post_likes")
