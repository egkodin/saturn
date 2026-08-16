from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Union
from uuid import uuid4

from fastapi import APIRouter, Cookie, Depends, File, HTTPException, Path, Query, Request, Response, UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.pagination import decode_cursor, encode_cursor
from app.core.logging import get_logger
from app.core.security import (
    apply_auth_cookies,
    clear_auth_cookies,
    create_access_token,
    create_refresh_token,
    decode_token,
    ensure_csrf_cookie,
    get_current_user,
    get_optional_current_user,
    get_refresh_family_id,
    get_token_jti,
    hash_password,
    issue_csrf_token,
    token_ttl_seconds,
    verify_password,
)
from app.db.database import get_db
from app.models.post import Post
from app.models.media import MediaObject
from app.models.message import ChatRoom, ChatRoomMember
from app.models.notification import Notification
from app.models.post import PostLike
from app.models.collab import CollabSession, CollabSessionParticipant
from app.models.user import User
from app.schemas.auth import (
    AuthSessionResponse,
    CurrentUserPublic,
    PasswordConfirmation,
    SessionStatusResponse,
    UserLogin,
    UserProfile,
    UserPublic,
    UserRegister,
    UserUpdate,
)
from app.schemas.post import PostOut
from app.schemas.common import Page
from app.services.media import create_media_from_upload, mark_media_delete_pending
from app.services.rate_limit import apply_rate_limit_headers, enforce_rate_limit, get_client_ip
from app.services.realtime import RealtimeUnavailable
from app.services.security_state import SecurityStateUnavailable


router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger("app.security")
async def _count_posts(db: AsyncSession, user_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count(Post.id)).where(Post.author_id == user_id, Post.is_published.is_(True))
            )
        )
        .scalar_one()
        or 0
    )


async def _user_public(db: AsyncSession, user: User, *, is_me: bool = False) -> Union[UserPublic, UserProfile]:
    payload = UserProfile.model_validate(user, from_attributes=True) if is_me else UserPublic.model_validate(
        user,
        from_attributes=True,
    )
    payload.posts_count = await _count_posts(db, user.id)
    payload.avatar_url = f"/api/media/{user.avatar_media_id}" if user.avatar_media_id else None
    if isinstance(payload, UserProfile):
        payload.is_me = is_me
    return payload


async def _current_user_public(db: AsyncSession, user: User) -> CurrentUserPublic:
    payload = CurrentUserPublic.model_validate(user, from_attributes=True)
    payload.posts_count = await _count_posts(db, user.id)
    payload.avatar_url = f"/api/media/{user.avatar_media_id}" if user.avatar_media_id else None
    return payload


async def _issue_session(response: Response, request: Request, db: AsyncSession, user: User) -> AuthSessionResponse:
    access_token, access_claims = create_access_token(user.id)
    refresh_token, refresh_claims = create_refresh_token(user.id)
    csrf_token = issue_csrf_token()
    apply_auth_cookies(response, access_token, refresh_token, csrf_token)
    try:
        await request.app.state.security_state.set_refresh_family_current(
            get_refresh_family_id(refresh_claims),
            get_token_jti(refresh_claims),
            token_ttl_seconds(refresh_claims),
        )
    except SecurityStateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc
    return AuthSessionResponse(user=await _current_user_public(db, user))


async def _revoke_cookie_token_if_present(
    request: Request,
    token: Optional[str],
    *,
    expected_type: str,
) -> None:
    if not token:
        return
    try:
        payload = decode_token(token)
        if payload.get("type") != expected_type:
            return
        security_state = request.app.state.security_state
        if expected_type == "access":
            await security_state.revoke_access_token(get_token_jti(payload), token_ttl_seconds(payload))
            return
        family_id = get_refresh_family_id(payload)
        await security_state.revoke_refresh_token(get_token_jti(payload), token_ttl_seconds(payload))
        await security_state.revoke_refresh_family(family_id, token_ttl_seconds(payload))
    except HTTPException:
        return
    except SecurityStateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc


@router.get("/csrf")
async def get_csrf_token(response: Response):
    ensure_csrf_cookie(response, issue_csrf_token())
    return {"status": "ok"}


@router.get("/session", response_model=SessionStatusResponse)
async def session_status(
    current_user: Optional[User] = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not current_user:
        return SessionStatusResponse(authenticated=False, user=None)
    return SessionStatusResponse(authenticated=True, user=await _current_user_public(db, current_user))


@router.post("/register", response_model=AuthSessionResponse, status_code=201)
async def register(
    data: UserRegister,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    client_ip = get_client_ip(request)
    apply_rate_limit_headers(
        response,
        await enforce_rate_limit(
            request,
            scope="auth:register:ip",
            key=client_ip,
            limit=3,
            window_seconds=15 * 60,
            fail_closed=True,
        ),
    )
    await enforce_rate_limit(
        request,
        scope="auth:register:ip:daily",
        key=client_ip,
        limit=10,
        window_seconds=24 * 60 * 60,
        fail_closed=True,
    )

    existing = await db.execute(
        select(User).where((User.email == data.email) | (User.username == data.username))
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Email or username already registered")

    user = User(
        username=data.username,
        email=data.email,
        hashed_password=hash_password(data.password),
        display_name=data.display_name or data.username,
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return await _issue_session(response, request, db, user)


@router.post("/login", response_model=AuthSessionResponse)
async def login(
    data: UserLogin,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    client_ip = get_client_ip(request)
    apply_rate_limit_headers(
        response,
        await enforce_rate_limit(
            request,
            scope="auth:login:ip",
            key=client_ip,
            limit=5,
            window_seconds=60,
            fail_closed=True,
        ),
    )
    await enforce_rate_limit(
        request,
        scope="auth:login:username",
        key=f"{client_ip}:{data.username}",
        limit=20,
        window_seconds=60 * 60,
        fail_closed=True,
    )

    result = await db.execute(select(User).where(User.username == data.username))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.hashed_password):
        logger.warning("Login failed")
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not user.is_active:
        logger.warning("Login blocked for inactive account")
        raise HTTPException(status_code=403, detail="Account deactivated")
    return await _issue_session(response, request, db, user)


@router.post("/refresh", response_model=AuthSessionResponse)
async def refresh(
    response: Response,
    request: Request,
    refresh_cookie: Optional[str] = Cookie(default=None, alias=settings.REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
):
    client_ip = get_client_ip(request)
    family_hint = "unknown"
    if refresh_cookie:
        try:
            payload_hint = decode_token(refresh_cookie)
            if payload_hint.get("type") == "refresh":
                family_hint = get_refresh_family_id(payload_hint)
        except HTTPException:
            family_hint = "invalid"
    apply_rate_limit_headers(
        response,
        await enforce_rate_limit(
            request,
            scope="auth:refresh",
            key=f"{client_ip}:{family_hint}",
            limit=12,
            window_seconds=5 * 60,
            fail_closed=True,
        ),
    )

    if not refresh_cookie:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    payload = decode_token(refresh_cookie)
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid token type")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    refresh_jti = get_token_jti(payload)
    refresh_family_id = get_refresh_family_id(payload)
    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Account unavailable")

    access_token, _access_claims = create_access_token(user.id)
    next_refresh_token, next_refresh_claims = create_refresh_token(
        user.id,
        family_id=refresh_family_id,
    )
    security_state = request.app.state.security_state
    try:
        rotation_result = await security_state.rotate_refresh_family(
            refresh_family_id,
            refresh_jti,
            get_token_jti(next_refresh_claims),
            token_ttl_seconds(next_refresh_claims),
        )
    except SecurityStateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc
    if rotation_result != "rotated":
        logger.warning("Refresh rotation rejected result=%s", rotation_result)
        raise HTTPException(status_code=401, detail="Refresh token expired")

    csrf_token = issue_csrf_token()
    apply_auth_cookies(response, access_token, next_refresh_token, csrf_token)
    return AuthSessionResponse(user=await _current_user_public(db, user))


@router.post("/logout", status_code=204)
async def logout(
    response: Response,
    request: Request,
    access_cookie: Optional[str] = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
    refresh_cookie: Optional[str] = Cookie(default=None, alias=settings.REFRESH_COOKIE_NAME),
):
    access_jti = None
    if access_cookie:
        try:
            access_payload = decode_token(access_cookie)
            if access_payload.get("type") == "access":
                access_jti = get_token_jti(access_payload)
        except HTTPException:
            pass
    await _revoke_cookie_token_if_present(request, access_cookie, expected_type="access")
    await _revoke_cookie_token_if_present(request, refresh_cookie, expected_type="refresh")
    clear_auth_cookies(response)
    if access_jti:
        try:
            await request.app.state.realtime.publish(
                {"type": "control", "action": "logout", "access_jti": access_jti}
            )
        except RealtimeUnavailable:
            logger.warning("Failed to publish logout control event")


@router.get("/me", response_model=CurrentUserPublic)
async def get_me(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _current_user_public(db, current_user)


@router.patch("/me", response_model=CurrentUserPublic)
async def update_me(
    data: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if data.display_name is not None:
        current_user.display_name = data.display_name.strip() or current_user.username
    if data.bio is not None:
        current_user.bio = data.bio.strip() or None
    if "avatar_id" in data.model_fields_set:
        if data.avatar_id != current_user.avatar_media_id:
            raise HTTPException(status_code=400, detail="Upload a new avatar through the avatar endpoint")
    db.add(current_user)
    await db.flush()
    await db.refresh(current_user)
    return await _current_user_public(db, current_user)


@router.post("/me/avatar")
async def upload_my_avatar(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    apply_rate_limit_headers(
        response,
        await enforce_rate_limit(
            request,
            scope="upload:avatar",
            key=str(current_user.id),
            limit=20,
            window_seconds=10 * 60,
            fail_closed=True,
        ),
    )
    media = await create_media_from_upload(
        db,
        request.app.state.storage,
        owner=current_user,
        kind="avatar",
        file=file,
        max_bytes=settings.MAX_AVATAR_UPLOAD_BYTES,
    )
    if current_user.avatar_media_id:
        old_result = await db.execute(
            select(MediaObject).where(MediaObject.id == current_user.avatar_media_id)
        )
        mark_media_delete_pending(old_result.scalar_one_or_none())
    current_user.avatar_media_id = media.id
    db.add(current_user)
    await db.commit()
    return {"media_id": media.id, "url": f"/api/media/{media.id}"}


@router.get("/users/{username}", response_model=UserProfile, response_model_exclude_none=True)
async def get_user_profile(
    username: str = Path(..., min_length=3, max_length=50),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    result = await db.execute(
        select(User).where(User.username == username.lower(), User.deleted_at.is_(None))
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return await _user_public(db, user, is_me=bool(current_user and current_user.id == user.id))


@router.get("/users/{username}/posts", response_model=Page[PostOut])
async def get_user_posts(
    username: str = Path(..., min_length=3, max_length=50),
    cursor: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    from app.routers.posts import serialize_posts_with_flags

    user_result = await db.execute(select(User).where(User.username == username.lower()))
    user = user_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    query = (
        select(Post)
        .options(
            selectinload(Post.author),
        )
        .where(Post.author_id == user.id, Post.is_published.is_(True))
    )
    decoded = decode_cursor(cursor)
    if decoded:
        created_at, item_id = decoded
        query = query.where(
            (Post.created_at < created_at)
            | ((Post.created_at == created_at) & (Post.id < item_id))
        )
    result = await db.execute(query.order_by(Post.created_at.desc(), Post.id.desc()).limit(limit + 1))
    rows = list(result.scalars().all())
    has_more = len(rows) > limit
    posts = rows[:limit]
    return Page(
        items=await serialize_posts_with_flags(db, posts, current_user),
        next_cursor=encode_cursor(posts[-1].created_at, posts[-1].id) if has_more and posts else None,
    )


@router.post("/me/deletion", status_code=204)
async def delete_my_account(
    data: PasswordConfirmation,
    request: Request,
    response: Response,
    access_cookie: Optional[str] = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
    refresh_cookie: Optional[str] = Cookie(default=None, alias=settings.REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await enforce_rate_limit(
        request,
        scope="auth:account-deletion",
        key=str(current_user.id),
        limit=3,
        window_seconds=60 * 60,
        fail_closed=True,
    )
    locked_result = await db.execute(select(User).where(User.id == current_user.id).with_for_update())
    user = locked_result.scalar_one()
    if not verify_password(data.password, user.hashed_password):
        raise HTTPException(status_code=403, detail="Password confirmation failed")

    reputation_losses = await db.execute(
        select(Post.author_id, func.count(PostLike.id))
        .join(Post, Post.id == PostLike.post_id)
        .where(PostLike.user_id == user.id, Post.author_id != user.id)
        .group_by(Post.author_id)
    )
    for author_id, count in reputation_losses.all():
        author_result = await db.execute(select(User).where(User.id == author_id).with_for_update())
        author = author_result.scalar_one_or_none()
        if author:
            author.reputation = max(author.reputation - 2 * int(count), 0)

    room_ids = list(
        (
            await db.execute(select(ChatRoomMember.room_id).where(ChatRoomMember.user_id == user.id))
        ).scalars().all()
    )
    if user.avatar_media_id:
        avatar_result = await db.execute(select(MediaObject).where(MediaObject.id == user.avatar_media_id))
        mark_media_delete_pending(avatar_result.scalar_one_or_none())
    await db.execute(delete(PostLike).where(PostLike.user_id == user.id))
    await db.execute(delete(Notification).where(Notification.user_id == user.id))
    await db.execute(delete(ChatRoomMember).where(ChatRoomMember.user_id == user.id))
    await db.execute(delete(CollabSessionParticipant).where(CollabSessionParticipant.user_id == user.id))
    await db.execute(delete(CollabSession).where(CollabSession.owner_id == user.id))
    await db.flush()
    for room_id in room_ids:
        member_exists = await db.execute(
            select(ChatRoomMember.id).where(ChatRoomMember.room_id == room_id).limit(1)
        )
        if member_exists.scalar_one_or_none() is None:
            room_result = await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))
            room = room_result.scalar_one_or_none()
            if room:
                await db.delete(room)

    suffix = f"{user.id}-{uuid4().hex[:12]}"
    user.username = f"deleted-{suffix}"
    user.email = f"deleted-{suffix}@invalid.local"
    user.display_name = "Deleted user"
    user.bio = None
    user.avatar_media_id = None
    user.is_active = False
    user.is_admin = False
    user.is_verified = False
    user.deleted_at = datetime.now(timezone.utc)
    db.add(user)
    await db.commit()
    try:
        await _revoke_cookie_token_if_present(request, access_cookie, expected_type="access")
        await _revoke_cookie_token_if_present(request, refresh_cookie, expected_type="refresh")
    except HTTPException:
        logger.warning("Account deleted but token revocation was unavailable user_id=%s", user.id)
    clear_auth_cookies(response)
    try:
        await request.app.state.realtime.publish(
            {"type": "control", "action": "delete", "user_id": user.id}
        )
    except RealtimeUnavailable:
        logger.warning("Failed to publish account deletion control event user_id=%s", user.id)
