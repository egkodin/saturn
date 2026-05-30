from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.security import get_current_admin
from app.db.database import get_db
from app.models.moderation import ModerationAction
from app.models.notification import Notification, NotificationType
from app.models.post import Comment, Post, PostLike
from app.models.user import User
from app.schemas.admin import (
    AdminDashboard,
    AdminStats,
    AdminUserOut,
    ModerationActionOut,
    ModerationReason,
    ProfileModerationRequest,
)
from app.services.notifications import create_notification

router = APIRouter(prefix="/admin", tags=["admin"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _trim_snapshot(value: Optional[str], limit: int = 1200) -> Optional[str]:
    if not value:
        return None
    value = value.strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _resolve_media_path(url: Optional[str]) -> Optional[Path]:
    if not url or not url.startswith("/api/media/"):
        return None
    relative_path = url.removeprefix("/api/media/").lstrip("/")
    candidate = (settings.media_path / relative_path).resolve()
    media_root = settings.media_path.resolve()
    if media_root in candidate.parents or candidate == media_root:
        return candidate
    return None


async def _count(db: AsyncSession, statement) -> int:
    return int((await db.execute(statement)).scalar_one() or 0)


async def _record_action(
    db: AsyncSession,
    *,
    admin: User,
    target_type: str,
    target_id: int,
    action: str,
    reason: str,
    target_user_id: Optional[int] = None,
    snapshot: Optional[str] = None,
) -> None:
    db.add(
        ModerationAction(
            admin_id=admin.id,
            target_type=target_type,
            target_id=target_id,
            target_user_id=target_user_id,
            action=action,
            reason=reason,
            snapshot=snapshot,
        )
    )


async def _unique_reset_username(db: AsyncSession, user_id: int) -> str:
    base = f"user{user_id}"
    candidate = base
    suffix = 2
    while True:
        result = await db.execute(select(User.id).where(User.username == candidate, User.id != user_id))
        if not result.scalar_one_or_none():
            return candidate
        candidate = f"{base}_{suffix}"
        suffix += 1


async def _notify_user(db: AsyncSession, *, user_id: int, title: str, body: str, link: Optional[str] = None) -> None:
    await create_notification(
        db,
        user_id=user_id,
        type=NotificationType.system,
        title=title,
        body=body,
        link=link,
    )


@router.get("/dashboard", response_model=AdminDashboard)
async def dashboard(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    since = _now() - timedelta(hours=24)
    stats = AdminStats(
        total_users=await _count(db, select(func.count(User.id))),
        active_users=await _count(db, select(func.count(User.id)).where(User.is_active.is_(True))),
        inactive_users=await _count(db, select(func.count(User.id)).where(User.is_active.is_(False))),
        admins=await _count(db, select(func.count(User.id)).where(User.is_admin.is_(True))),
        published_posts=await _count(db, select(func.count(Post.id)).where(Post.is_published.is_(True))),
        hidden_posts=await _count(db, select(func.count(Post.id)).where(Post.is_published.is_(False))),
        visible_comments=await _count(db, select(func.count(Comment.id)).where(Comment.is_deleted.is_(False))),
        hidden_comments=await _count(db, select(func.count(Comment.id)).where(Comment.is_deleted.is_(True))),
        likes=await _count(db, select(func.count(PostLike.id))),
        unread_notifications=await _count(db, select(func.count(Notification.id)).where(Notification.is_read.is_(False))),
        new_users_24h=await _count(db, select(func.count(User.id)).where(User.created_at >= since)),
        moderation_actions=await _count(db, select(func.count(ModerationAction.id))),
    )

    users_result = await db.execute(select(User).order_by(User.created_at.desc()).limit(20))
    actions_result = await db.execute(
        select(ModerationAction)
        .options(selectinload(ModerationAction.admin), selectinload(ModerationAction.target_user))
        .order_by(ModerationAction.created_at.desc())
        .limit(20)
    )
    return AdminDashboard(
        stats=stats,
        recent_users=[AdminUserOut.model_validate(user, from_attributes=True) for user in users_result.scalars().all()],
        recent_actions=[
            ModerationActionOut.model_validate(action, from_attributes=True)
            for action in actions_result.scalars().all()
        ],
    )


@router.get("/users", response_model=list[AdminUserOut])
async def users(
    q: str = Query("", max_length=80),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    statement = select(User).order_by(User.created_at.desc()).limit(limit)
    term = q.strip()
    if term:
        pattern = f"%{term}%"
        statement = (
            select(User)
            .where((User.username.ilike(pattern)) | (User.display_name.ilike(pattern)) | (User.email.ilike(pattern)))
            .order_by(User.created_at.desc())
            .limit(limit)
        )
    result = await db.execute(statement)
    return [AdminUserOut.model_validate(user, from_attributes=True) for user in result.scalars().all()]


@router.delete("/posts/{post_id}", status_code=204)
async def hide_post(
    post_id: int,
    data: ModerationReason,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    result = await db.execute(select(Post).options(selectinload(Post.author)).where(Post.id == post_id))
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    if not post.is_published:
        raise HTTPException(status_code=409, detail="Post is already hidden")

    post.is_published = False
    post.moderation_reason = data.reason
    post.moderated_at = _now()
    post.moderated_by_id = admin.id
    image_path = _resolve_media_path(post.image_url)
    post.image_url = None
    db.add(post)
    await _record_action(
        db,
        admin=admin,
        target_type="post",
        target_id=post.id,
        target_user_id=post.author_id,
        action="hide_post",
        reason=data.reason,
        snapshot=_trim_snapshot(post.content),
    )
    await _notify_user(
        db,
        user_id=post.author_id,
        title="Пост удалён модератором",
        body=f"Причина: {data.reason}",
        link="/feed",
    )
    if image_path and image_path.exists():
        image_path.unlink(missing_ok=True)


@router.delete("/comments/{comment_id}", status_code=204)
async def hide_comment(
    comment_id: int,
    data: ModerationReason,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    result = await db.execute(
        select(Comment).options(selectinload(Comment.author), selectinload(Comment.post)).where(Comment.id == comment_id)
    )
    comment = result.scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")
    if comment.is_deleted:
        raise HTTPException(status_code=409, detail="Comment is already hidden")

    comment.is_deleted = True
    comment.moderation_reason = data.reason
    comment.moderated_at = _now()
    comment.moderated_by_id = admin.id
    db.add(comment)
    await _record_action(
        db,
        admin=admin,
        target_type="comment",
        target_id=comment.id,
        target_user_id=comment.author_id,
        action="hide_comment",
        reason=data.reason,
        snapshot=_trim_snapshot(comment.content),
    )
    await _notify_user(
        db,
        user_id=comment.author_id,
        title="Комментарий удалён модератором",
        body=f"Причина: {data.reason}",
        link=f"/post?id={comment.post_id}",
    )


@router.post("/users/{user_id}/reset-profile", status_code=204)
async def reset_user_profile(
    user_id: int,
    data: ProfileModerationRequest,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="You cannot reset your own profile")
    if user.is_admin:
        raise HTTPException(status_code=400, detail="Admin profiles cannot be reset")

    old_identity = f"@{user.username} / {user.display_name or ''} / {user.avatar_url or ''}".strip()
    old_avatar_path = _resolve_media_path(user.avatar_url) if data.reset_avatar else None
    reset_parts: list[str] = []
    if data.reset_username:
        user.username = await _unique_reset_username(db, user.id)
        user.display_name = f"Пользователь {user.id}"
        reset_parts.append("ник")
    if data.reset_avatar:
        user.avatar_url = None
        reset_parts.append("фото профиля")
    db.add(user)
    reset_label = " и ".join(reset_parts)
    await _record_action(
        db,
        admin=admin,
        target_type="user",
        target_id=user.id,
        target_user_id=user.id,
        action="reset_profile_" + "_".join(reset_parts).replace(" ", "_"),
        reason=data.reason,
        snapshot=_trim_snapshot(old_identity),
    )
    await _notify_user(
        db,
        user_id=user.id,
        title="Профиль изменён модератором",
        body=f"Сброшено: {reset_label}. Причина: {data.reason}",
        link=f"/profile?u={user.username}",
    )
    if old_avatar_path and old_avatar_path.exists():
        old_avatar_path.unlink(missing_ok=True)


@router.post("/users/{user_id}/ban", status_code=204)
async def ban_user(
    user_id: int,
    data: ModerationReason,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="You cannot ban yourself")
    if user.is_admin:
        raise HTTPException(status_code=400, detail="Admin users cannot be banned")
    if not user.is_active:
        raise HTTPException(status_code=409, detail="User is already banned")

    user.is_active = False
    db.add(user)
    await _record_action(
        db,
        admin=admin,
        target_type="user",
        target_id=user.id,
        target_user_id=user.id,
        action="ban_user",
        reason=data.reason,
        snapshot=_trim_snapshot(f"@{user.username} / {user.display_name or ''} / {user.email}"),
    )
    await _notify_user(
        db,
        user_id=user.id,
        title="Аккаунт заблокирован",
        body=f"Причина: {data.reason}",
        link=None,
    )
