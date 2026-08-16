from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.pagination import decode_cursor, encode_cursor
from app.core.security import get_current_admin
from app.db.database import get_db
from app.models.moderation import ModerationAction
from app.models.media import MediaObject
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
from app.schemas.common import Page
from app.services.media import mark_media_delete_pending
from app.services.notifications import create_notification
from app.services.rate_limit import enforce_rate_limit
from app.services.realtime import RealtimeUnavailable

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


async def _limit_admin_mutation(request: Request, admin: User) -> None:
    await enforce_rate_limit(
        request,
        scope="admin:mutation",
        key=str(admin.id),
        limit=30,
        window_seconds=60,
        fail_closed=True,
    )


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
    counts = await db.execute(
        select(
            select(func.count(User.id)).scalar_subquery().label("total_users"),
            select(func.count(User.id)).where(User.is_active.is_(True)).scalar_subquery().label("active_users"),
            select(func.count(User.id)).where(User.is_active.is_(False)).scalar_subquery().label("inactive_users"),
            select(func.count(User.id)).where(User.is_admin.is_(True)).scalar_subquery().label("admins"),
            select(func.count(Post.id)).where(Post.is_published.is_(True)).scalar_subquery().label("published_posts"),
            select(func.count(Post.id)).where(Post.is_published.is_(False)).scalar_subquery().label("hidden_posts"),
            select(func.count(Comment.id)).where(Comment.is_deleted.is_(False)).scalar_subquery().label("visible_comments"),
            select(func.count(Comment.id)).where(Comment.is_deleted.is_(True)).scalar_subquery().label("hidden_comments"),
            select(func.count(PostLike.id)).scalar_subquery().label("likes"),
            select(func.count(Notification.id)).where(Notification.is_read.is_(False)).scalar_subquery().label("unread_notifications"),
            select(func.count(User.id)).where(User.created_at >= since).scalar_subquery().label("new_users_24h"),
            select(func.count(ModerationAction.id)).scalar_subquery().label("moderation_actions"),
        )
    )
    return AdminDashboard(stats=AdminStats(**dict(counts.one()._mapping)))


@router.get("/users", response_model=Page[AdminUserOut])
async def users(
    q: str = Query("", max_length=80),
    cursor: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    statement = select(User)
    term = q.strip()
    if term:
        pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        statement = (
            select(User)
            .where(
                (User.username.ilike(pattern, escape="\\"))
                | (User.display_name.ilike(pattern, escape="\\"))
                | (User.email.ilike(pattern, escape="\\"))
            )
        )
    decoded = decode_cursor(cursor)
    if decoded:
        created_at, item_id = decoded
        statement = statement.where(
            or_(User.created_at < created_at, and_(User.created_at == created_at, User.id < item_id))
        )
    result = await db.execute(statement.order_by(desc(User.created_at), desc(User.id)).limit(limit + 1))
    rows = list(result.scalars().all())
    has_more = len(rows) > limit
    items = rows[:limit]
    serialized = []
    for user in items:
        payload = AdminUserOut.model_validate(user, from_attributes=True)
        payload.avatar_url = f"/api/media/{user.avatar_media_id}" if user.avatar_media_id else None
        serialized.append(payload)
    return Page(
        items=serialized,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if has_more and items else None,
    )


@router.get("/actions", response_model=Page[ModerationActionOut])
async def moderation_actions(
    cursor: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    statement = select(ModerationAction).options(
        selectinload(ModerationAction.admin),
        selectinload(ModerationAction.target_user),
    )
    decoded = decode_cursor(cursor)
    if decoded:
        created_at, item_id = decoded
        statement = statement.where(
            or_(
                ModerationAction.created_at < created_at,
                and_(ModerationAction.created_at == created_at, ModerationAction.id < item_id),
            )
        )
    result = await db.execute(
        statement.order_by(desc(ModerationAction.created_at), desc(ModerationAction.id)).limit(limit + 1)
    )
    rows = list(result.scalars().all())
    has_more = len(rows) > limit
    items = rows[:limit]
    return Page(
        items=[ModerationActionOut.model_validate(item, from_attributes=True) for item in items],
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if has_more and items else None,
    )


@router.post("/posts/{post_id}/hide", status_code=204)
async def hide_post(
    post_id: int,
    data: ModerationReason,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    await _limit_admin_mutation(request, admin)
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
    if post.image_media_id:
        media_result = await db.execute(select(MediaObject).where(MediaObject.id == post.image_media_id))
        mark_media_delete_pending(media_result.scalar_one_or_none())
        post.image_media_id = None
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


@router.post("/comments/{comment_id}/hide", status_code=204)
async def hide_comment(
    comment_id: int,
    data: ModerationReason,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    await _limit_admin_mutation(request, admin)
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
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    await _limit_admin_mutation(request, admin)
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="You cannot reset your own profile")
    if user.is_admin:
        raise HTTPException(status_code=400, detail="Admin profiles cannot be reset")

    old_identity = f"@{user.username} / {user.display_name or ''} / media:{user.avatar_media_id or '-'}".strip()
    reset_parts: list[str] = []
    if data.reset_username:
        user.username = await _unique_reset_username(db, user.id)
        user.display_name = f"Пользователь {user.id}"
        reset_parts.append("ник")
    if data.reset_avatar:
        if user.avatar_media_id:
            media_result = await db.execute(select(MediaObject).where(MediaObject.id == user.avatar_media_id))
            mark_media_delete_pending(media_result.scalar_one_or_none())
        user.avatar_media_id = None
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


@router.post("/users/{user_id}/ban", status_code=204)
async def ban_user(
    user_id: int,
    data: ModerationReason,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    await _limit_admin_mutation(request, admin)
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
    await db.commit()
    try:
        await request.app.state.realtime.publish(
            {"type": "control", "action": "ban", "user_id": user.id}
        )
    except RealtimeUnavailable:
        logger.warning("User banned but realtime control event was unavailable user_id=%s", user.id)
