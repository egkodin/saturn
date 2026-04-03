from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Body, Cookie, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.security import (
    apply_auth_cookies,
    clear_auth_cookies,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    get_optional_current_user,
    hash_password,
    verify_password,
)
from app.db.database import get_db
from app.models.post import Post
from app.models.user import User
from app.schemas.auth import (
    RefreshRequest,
    TokenResponse,
    UserLogin,
    UserProfile,
    UserPublic,
    UserRegister,
    UserUpdate,
)
from app.schemas.post import PostOut

router = APIRouter(prefix="/auth", tags=["auth"])
ALLOWED_AVATAR_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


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


def _issue_tokens(response: Response, user: User) -> TokenResponse:
    access = create_access_token({"sub": str(user.id)})
    refresh = create_refresh_token({"sub": str(user.id)})
    apply_auth_cookies(response, access, refresh)
    return TokenResponse(access_token=access, refresh_token=refresh)


async def _user_public(db: AsyncSession, user: User, *, is_me: bool = False) -> UserPublic | UserProfile:
    payload = UserProfile.model_validate(user, from_attributes=True) if is_me else UserPublic.model_validate(
        user,
        from_attributes=True,
    )
    payload.posts_count = await _count_posts(db, user.id)
    if isinstance(payload, UserProfile):
        payload.is_me = is_me
    return payload


async def _post_with_flags(db: AsyncSession, post: Post, viewer: User | None = None) -> PostOut:
    payload = PostOut.model_validate(post, from_attributes=True)
    payload.comments_count = len(post.comments)
    if viewer:
        payload.liked_by_me = any(like.user_id == viewer.id for like in post.post_likes)
    return payload


def _resolve_old_avatar_path(avatar_url: str | None) -> Path | None:
    if not avatar_url or not avatar_url.startswith("/api/media/"):
        return None
    relative_path = avatar_url.removeprefix("/api/media/").lstrip("/")
    candidate = (settings.media_path / relative_path).resolve()
    media_root = settings.media_path.resolve()
    if media_root in candidate.parents or candidate == media_root:
        return candidate
    return None


@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(data: UserRegister, response: Response, db: AsyncSession = Depends(get_db)):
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
    return _issue_tokens(response, user)


@router.post("/login", response_model=TokenResponse)
async def login(data: UserLogin, response: Response, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.username == data.username))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account deactivated")
    return _issue_tokens(response, user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    response: Response,
    data: RefreshRequest | None = Body(default=None),
    refresh_cookie: str | None = Cookie(default=None, alias=settings.REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
):
    refresh_token = data.refresh_token if data and data.refresh_token else refresh_cookie
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    payload = decode_token(refresh_token)
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=400, detail="Invalid token type")
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=404, detail="User not found")
    return _issue_tokens(response, user)


@router.post("/logout", status_code=204)
async def logout(response: Response):
    clear_auth_cookies(response)


@router.get("/me", response_model=UserPublic)
async def get_me(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _user_public(db, current_user)


@router.patch("/me", response_model=UserPublic)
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
        current_user.avatar_url = data.avatar_url.strip() or None
    db.add(current_user)
    await db.flush()
    await db.refresh(current_user)
    return await _user_public(db, current_user)


@router.post("/me/avatar", response_model=UserPublic)
async def upload_my_avatar(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if file.content_type not in ALLOWED_AVATAR_TYPES:
        raise HTTPException(status_code=400, detail="Поддерживаются только JPG, PNG и WEBP")

    payload = await file.read()
    if not payload:
        raise HTTPException(status_code=400, detail="Файл пустой")
    if len(payload) > settings.MAX_AVATAR_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="Файл слишком большой")

    avatars_dir = settings.media_path / "avatars"
    avatars_dir.mkdir(parents=True, exist_ok=True)

    old_avatar_path = _resolve_old_avatar_path(current_user.avatar_url)
    extension = ALLOWED_AVATAR_TYPES[file.content_type]
    filename = f"{current_user.id}-{uuid4().hex}{extension}"
    destination = avatars_dir / filename
    destination.write_bytes(payload)

    current_user.avatar_url = f"/api/media/avatars/{filename}"
    db.add(current_user)
    await db.flush()
    await db.refresh(current_user)

    if old_avatar_path and old_avatar_path.exists() and old_avatar_path != destination:
        old_avatar_path.unlink(missing_ok=True)

    return await _user_public(db, current_user)


@router.get("/users/{username}", response_model=UserProfile)
async def get_user_profile(
    username: str,
    db: AsyncSession = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    result = await db.execute(select(User).where(User.username == username.lower()))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return await _user_public(db, user, is_me=bool(current_user and current_user.id == user.id))


@router.get("/users/{username}/posts", response_model=list[PostOut])
async def get_user_posts(
    username: str,
    db: AsyncSession = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    user_result = await db.execute(select(User).where(User.username == username.lower()))
    user = user_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    result = await db.execute(
        select(Post)
        .options(
            selectinload(Post.author),
            selectinload(Post.comments),
            selectinload(Post.post_likes),
        )
        .where(Post.author_id == user.id, Post.is_published.is_(True))
        .order_by(Post.created_at.desc())
    )
    posts = result.scalars().all()
    return [await _post_with_flags(db, post, current_user) for post in posts]
