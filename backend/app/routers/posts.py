from __future__ import annotations

from typing import Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.security import get_current_user, get_optional_current_user
from app.db.database import get_db
from app.models.notification import NotificationType
from app.models.post import Comment, Post, PostLike
from app.models.user import User
from app.schemas.post import CommentCreate, CommentOut, PostCreate, PostDetail, PostOut, PostUpdate
from app.services.notifications import create_notification
from app.services.rate_limit import apply_rate_limit_headers, enforce_rate_limit
from app.services.uploads import save_limited_upload

router = APIRouter(prefix="/posts", tags=["posts"])

ALLOWED_POST_IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _looks_like_declared_image(payload: bytes, content_type: str) -> bool:
    if content_type == "image/jpeg":
        return payload.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return payload.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/gif":
        return payload.startswith((b"GIF87a", b"GIF89a"))
    if content_type == "image/webp":
        return len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"
    return False


def _resolve_post_image_path(image_url: Optional[str]):
    if not image_url or not image_url.startswith("/api/media/posts/"):
        return None
    relative_path = image_url.removeprefix("/api/media/").lstrip("/")
    candidate = (settings.media_path / relative_path).resolve()
    media_root = settings.media_path.resolve()
    if media_root in candidate.parents or candidate == media_root:
        return candidate
    return None


def _post_image_belongs_to_user(image_url: Optional[str], user_id: int) -> bool:
    if not image_url:
        return True
    prefix = f"/api/media/posts/{user_id}-"
    return image_url.startswith(prefix)


def _validate_owned_post_image(image_url: Optional[str], user_id: int) -> None:
    if image_url and not image_url.startswith("/api/media/posts/"):
        raise HTTPException(status_code=400, detail="Invalid post image")
    if image_url and not _post_image_belongs_to_user(image_url, user_id):
        raise HTTPException(status_code=403, detail="You can only attach images you uploaded")


def _serialize_post(
    post: Post,
    *,
    comments_count: int = 0,
    liked_by_me: bool = False,
) -> PostOut:
    payload = PostOut.model_validate(post, from_attributes=True)
    payload.comments_count = comments_count
    payload.liked_by_me = liked_by_me
    return payload


async def _comment_counts_by_post(db: AsyncSession, post_ids: list[int]) -> dict[int, int]:
    if not post_ids:
        return {}
    result = await db.execute(
        select(Comment.post_id, func.count(Comment.id))
        .where(Comment.post_id.in_(post_ids), Comment.is_deleted.is_(False))
        .group_by(Comment.post_id)
    )
    return {int(post_id): int(count) for post_id, count in result.all()}


async def _liked_post_ids(db: AsyncSession, post_ids: list[int], viewer: Optional[User]) -> set[int]:
    if not post_ids or not viewer:
        return set()
    result = await db.execute(
        select(PostLike.post_id).where(
            PostLike.post_id.in_(post_ids),
            PostLike.user_id == viewer.id,
        )
    )
    return {int(post_id) for post_id in result.scalars().all()}


async def serialize_posts_with_flags(
    db: AsyncSession,
    posts: list[Post],
    viewer: Optional[User] = None,
) -> list[PostOut]:
    post_ids = [post.id for post in posts]
    comment_counts = await _comment_counts_by_post(db, post_ids)
    liked_ids = await _liked_post_ids(db, post_ids, viewer)
    return [
        _serialize_post(
            post,
            comments_count=comment_counts.get(post.id, 0),
            liked_by_me=post.id in liked_ids,
        )
        for post in posts
    ]


@router.get("/", response_model=list[PostOut])
async def get_feed(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    result = await db.execute(
        select(Post)
        .options(
            selectinload(Post.author),
        )
        .where(Post.is_published.is_(True))
        .order_by(desc(Post.created_at))
        .offset(skip)
        .limit(limit)
    )
    posts = result.scalars().all()
    return await serialize_posts_with_flags(db, posts, current_user)


@router.post("/", response_model=PostOut, status_code=201)
async def create_post(
    data: PostCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    image_url = (data.image_url or "").strip() or None
    _validate_owned_post_image(image_url, current_user.id)

    post = Post(
        author_id=current_user.id,
        title=(data.title or "").strip() or None,
        content=data.content.strip(),
        image_url=image_url,
        ai_assisted=data.ai_assisted,
        human_contribution=data.human_contribution,
        ai_contribution=data.ai_contribution,
        ai_model=data.ai_model,
    )
    db.add(post)
    await db.flush()
    await db.refresh(post, ["author"])
    return _serialize_post(post)


@router.post("/images")
async def upload_post_image(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    apply_rate_limit_headers(
        response,
        await enforce_rate_limit(
            request,
            scope="upload:post-image",
            key=str(current_user.id),
            limit=20,
            window_seconds=10 * 60,
            fail_closed=False,
        ),
    )
    if file.content_type not in ALLOWED_POST_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Поддерживаются только JPG, PNG, WEBP и GIF")

    images_dir = settings.media_path / "posts"

    extension = ALLOWED_POST_IMAGE_TYPES[file.content_type]
    filename = f"{current_user.id}-{uuid4().hex}{extension}"
    destination = images_dir / filename
    await save_limited_upload(
        file,
        destination=destination,
        max_bytes=settings.MAX_POST_IMAGE_UPLOAD_BYTES,
        allowed_types=ALLOWED_POST_IMAGE_TYPES,
        looks_like_declared_type=_looks_like_declared_image,
        invalid_type_detail="Поддерживаются только JPG, PNG, WEBP и GIF",
        empty_detail="Файл пустой",
        too_large_detail="Изображение слишком большое",
        invalid_format_detail="Файл не похож на выбранный формат изображения",
    )

    return {"image_url": f"/api/media/posts/{filename}"}


@router.get("/{post_id}", response_model=PostDetail)
async def get_post(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    result = await db.execute(
        select(Post)
        .options(
            selectinload(Post.author),
            selectinload(Post.comments).selectinload(Comment.author),
            selectinload(Post.post_likes),
        )
        .where(Post.id == post_id, Post.is_published.is_(True))
    )
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    payload = PostDetail.model_validate(post, from_attributes=True)
    payload.comments = [
        CommentOut.model_validate(comment, from_attributes=True)
        for comment in post.comments
        if not comment.is_deleted
    ]
    payload.comments_count = len(payload.comments)
    if current_user:
        payload.liked_by_me = any(like.user_id == current_user.id for like in post.post_likes)
    return payload


@router.patch("/{post_id}", response_model=PostOut)
async def update_post(
    post_id: int,
    data: PostUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Post)
        .options(selectinload(Post.author))
        .where(Post.id == post_id, Post.is_published.is_(True))
    )
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    if post.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your post")

    if data.title is not None:
        post.title = data.title.strip() or None
    if data.content is not None:
        post.content = data.content.strip()
    if data.image_url is not None:
        old_image_url = post.image_url
        old_image_path = _resolve_post_image_path(post.image_url)
        new_image_url = data.image_url.strip() or None
        _validate_owned_post_image(new_image_url, current_user.id)
        post.image_url = new_image_url
        if (
            old_image_path
            and old_image_path.exists()
            and old_image_url != new_image_url
            and _post_image_belongs_to_user(old_image_url, current_user.id)
        ):
            old_image_path.unlink(missing_ok=True)
    db.add(post)
    await db.flush()
    await db.refresh(post, ["author"])
    return (await serialize_posts_with_flags(db, [post], current_user))[0]


@router.delete("/{post_id}", status_code=204)
async def delete_post(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Post).where(Post.id == post_id, Post.is_published.is_(True)))
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    if post.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your post")
    image_path = _resolve_post_image_path(post.image_url)
    await db.delete(post)
    if image_path and image_path.exists() and _post_image_belongs_to_user(post.image_url, current_user.id):
        image_path.unlink(missing_ok=True)


@router.post("/{post_id}/like", status_code=200)
async def toggle_like(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Post).where(Post.id == post_id, Post.is_published.is_(True)))
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    existing = await db.execute(
        select(PostLike).where(PostLike.post_id == post_id, PostLike.user_id == current_user.id)
    )
    like = existing.scalar_one_or_none()

    if like:
        await db.delete(like)
        action = "unliked"
    else:
        db.add(PostLike(post_id=post_id, user_id=current_user.id))
        try:
            await db.flush()
            action = "liked"
            if post.author_id != current_user.id:
                author_result = await db.execute(select(User).where(User.id == post.author_id))
                author = author_result.scalar_one_or_none()
                if author:
                    author.reputation += 2
                await create_notification(
                    db,
                    user_id=post.author_id,
                    type=NotificationType.like,
                    title="Новый лайк",
                    body=f"@{current_user.username} оценил твой пост",
                    link=f"/post?id={post.id}",
                )
        except IntegrityError:
            await db.rollback()
            raise HTTPException(status_code=409, detail="Like already exists")

    likes_count = int(
        (
            await db.execute(select(func.count(PostLike.id)).where(PostLike.post_id == post_id))
        )
        .scalar_one()
        or 0
    )
    post.likes = likes_count
    db.add(post)
    await db.flush()
    return {"action": action, "likes": likes_count}


@router.post("/{post_id}/comments", response_model=CommentOut, status_code=201)
async def add_comment(
    post_id: int,
    data: CommentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Post).where(Post.id == post_id, Post.is_published.is_(True)))
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    comment = Comment(post_id=post_id, author_id=current_user.id, content=data.content.strip())
    db.add(comment)
    await db.flush()
    await db.refresh(comment, ["author"])

    if post.author_id != current_user.id:
        await create_notification(
            db,
            user_id=post.author_id,
            type=NotificationType.comment,
            title="Новый комментарий",
            body=f"@{current_user.username} оставил комментарий к твоему посту",
            link=f"/post?id={post.id}",
        )
    return comment


@router.get("/{post_id}/comments", response_model=list[CommentOut])
async def get_comments(post_id: int, db: AsyncSession = Depends(get_db)):
    post_exists = await db.execute(select(Post.id).where(Post.id == post_id, Post.is_published.is_(True)))
    if not post_exists.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Post not found")

    result = await db.execute(
        select(Comment)
        .options(selectinload(Comment.author))
        .where(Comment.post_id == post_id, Comment.is_deleted.is_(False))
        .order_by(Comment.created_at)
    )
    return result.scalars().all()
