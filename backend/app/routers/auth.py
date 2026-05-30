from __future__ import annotations

from pathlib import Path
from typing import Optional, Union
from uuid import uuid4

from fastapi import APIRouter, Cookie, Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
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
from app.models.user import User
from app.schemas.auth import (
    AuthSessionResponse,
    CurrentUserPublic,
    SessionStatusResponse,
    UserLogin,
    UserProfile,
    UserPublic,
    UserRegister,
    UserUpdate,
)
from app.schemas.post import PostOut
from app.services.rate_limit import apply_rate_limit_headers, enforce_rate_limit, get_client_ip
from app.services.security_state import SecurityStateUnavailable
from app.services.uploads import save_limited_upload


router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger("app.security")
ALLOWED_AVATAR_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


def _looks_like_declared_image(payload: bytes, content_type: str) -> bool:
    if content_type == "image/jpeg":
        return payload.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return payload.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/webp":
        return len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"
    return False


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
    if isinstance(payload, UserProfile):
        payload.is_me = is_me
    return payload


async def _current_user_public(db: AsyncSession, user: User) -> CurrentUserPublic:
    payload = CurrentUserPublic.model_validate(user, from_attributes=True)
    payload.posts_count = await _count_posts(db, user.id)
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
    return AuthSessionResponse(user=await _current_user_public(db, user), token_type="cookie")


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


def _avatar_url_belongs_to_user(avatar_url: Optional[str], user_id: int) -> bool:
    if not avatar_url:
        return True
    return avatar_url.startswith(f"/api/media/avatars/{user_id}-")


def _validate_owned_avatar_url(avatar_url: Optional[str], user_id: int) -> None:
    if not avatar_url:
        return
    if not avatar_url.startswith("/api/media/avatars/") or not _avatar_url_belongs_to_user(avatar_url, user_id):
        raise HTTPException(status_code=400, detail="Invalid avatar URL")


def _resolve_old_avatar_path(avatar_url: Optional[str], user_id: int) -> Optional[Path]:
    if not avatar_url or not _avatar_url_belongs_to_user(avatar_url, user_id):
        return None
    relative_path = avatar_url.removeprefix("/api/media/avatars/").lstrip("/")
    if "/" in relative_path or "\\" in relative_path or ".." in relative_path:
        return None
    relative_path = f"avatars/{relative_path}"
    candidate = (settings.media_path / relative_path).resolve()
    media_root = settings.media_path.resolve()
    if media_root in candidate.parents or candidate == media_root:
        return candidate
    return None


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
        raise HTTPException(status_code=400, detail="Email or username already registered")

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
        logger.warning("Login failure username=%s ip=%s", data.username, client_ip)
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not user.is_active:
        logger.warning("Login blocked for inactive user username=%s ip=%s", data.username, client_ip)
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
        raise HTTPException(status_code=400, detail="Invalid token type")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    refresh_jti = get_token_jti(payload)
    refresh_family_id = get_refresh_family_id(payload)
    security_state = request.app.state.security_state
    try:
        if await security_state.is_refresh_family_revoked(refresh_family_id):
            logger.warning("Refresh reuse blocked for revoked family=%s", refresh_family_id)
            raise HTTPException(status_code=401, detail="Refresh token expired")
        if await security_state.is_refresh_token_revoked(refresh_jti):
            logger.warning("Refresh reuse detected jti=%s family=%s", refresh_jti, refresh_family_id)
            await security_state.revoke_refresh_family(refresh_family_id, token_ttl_seconds(payload))
            raise HTTPException(status_code=401, detail="Refresh token expired")
        current_family_jti = await security_state.get_refresh_family_current(refresh_family_id)
        if current_family_jti != refresh_jti:
            logger.warning("Refresh family mismatch family=%s presented=%s current=%s", refresh_family_id, refresh_jti, current_family_jti)
            await security_state.revoke_refresh_family(refresh_family_id, token_ttl_seconds(payload))
            await security_state.revoke_refresh_token(refresh_jti, token_ttl_seconds(payload))
            raise HTTPException(status_code=401, detail="Refresh token expired")
        await security_state.revoke_refresh_token(refresh_jti, token_ttl_seconds(payload))
    except SecurityStateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc

    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=404, detail="User not found")

    access_token, _access_claims = create_access_token(user.id)
    next_refresh_token, next_refresh_claims = create_refresh_token(
        user.id,
        family_id=refresh_family_id,
    )
    csrf_token = issue_csrf_token()
    apply_auth_cookies(response, access_token, next_refresh_token, csrf_token)
    try:
        await security_state.set_refresh_family_current(
            refresh_family_id,
            get_token_jti(next_refresh_claims),
            token_ttl_seconds(next_refresh_claims),
        )
    except SecurityStateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc
    return AuthSessionResponse(user=await _current_user_public(db, user), token_type="cookie")


@router.post("/logout", status_code=204)
async def logout(
    response: Response,
    request: Request,
    access_cookie: Optional[str] = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
    refresh_cookie: Optional[str] = Cookie(default=None, alias=settings.REFRESH_COOKIE_NAME),
):
    await _revoke_cookie_token_if_present(request, access_cookie, expected_type="access")
    await _revoke_cookie_token_if_present(request, refresh_cookie, expected_type="refresh")
    clear_auth_cookies(response)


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
    if data.avatar_url is not None:
        avatar_url = data.avatar_url.strip() or None
        _validate_owned_avatar_url(avatar_url, current_user.id)
        current_user.avatar_url = avatar_url
    db.add(current_user)
    await db.flush()
    await db.refresh(current_user)
    return await _current_user_public(db, current_user)


@router.post("/me/avatar", response_model=CurrentUserPublic)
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
    if file.content_type not in ALLOWED_AVATAR_TYPES:
        raise HTTPException(status_code=400, detail="Поддерживаются только JPG, PNG и WEBP")

    avatars_dir = settings.media_path / "avatars"

    old_avatar_path = _resolve_old_avatar_path(current_user.avatar_url, current_user.id)
    extension = ALLOWED_AVATAR_TYPES[file.content_type]
    filename = f"{current_user.id}-{uuid4().hex}{extension}"
    destination = avatars_dir / filename
    await save_limited_upload(
        file,
        destination=destination,
        max_bytes=settings.MAX_AVATAR_UPLOAD_BYTES,
        allowed_types=ALLOWED_AVATAR_TYPES,
        looks_like_declared_type=_looks_like_declared_image,
        invalid_type_detail="Поддерживаются только JPG, PNG и WEBP",
        empty_detail="Файл пустой",
        too_large_detail="Файл слишком большой",
        invalid_format_detail="Файл не похож на выбранный формат изображения",
    )

    current_user.avatar_url = f"/api/media/avatars/{filename}"
    db.add(current_user)
    await db.flush()
    await db.refresh(current_user)

    if old_avatar_path and old_avatar_path.exists() and old_avatar_path != destination:
        old_avatar_path.unlink(missing_ok=True)

    return await _current_user_public(db, current_user)


@router.get("/users/{username}", response_model=UserProfile, response_model_exclude_none=True)
async def get_user_profile(
    username: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    result = await db.execute(select(User).where(User.username == username.lower()))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return await _user_public(db, user, is_me=bool(current_user and current_user.id == user.id))


@router.get("/users/{username}/posts", response_model=list[PostOut])
async def get_user_posts(
    username: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    from app.routers.posts import serialize_posts_with_flags

    user_result = await db.execute(select(User).where(User.username == username.lower()))
    user = user_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    result = await db.execute(
        select(Post)
        .options(
            selectinload(Post.author),
        )
        .where(Post.author_id == user.id, Post.is_published.is_(True))
        .order_by(Post.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    posts = result.scalars().all()
    return await serialize_posts_with_flags(db, posts, current_user)
