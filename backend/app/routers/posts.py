from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.pagination import decode_cursor, encode_cursor
from app.core.security import get_current_user, get_optional_current_user
from app.db.database import get_db
from app.models.notification import NotificationType
from app.models.media import MediaObject
from app.models.post import Comment, Post, PostLike
from app.models.user import User
from app.schemas.post import CommentCreate, CommentOut, PostCreate, PostDetail, PostOut, PostUpdate
from app.schemas.common import Page
from app.services.notifications import create_notification
from app.services.media import create_media_from_upload, get_owned_ready_media, mark_media_delete_pending
from app.services.rate_limit import apply_rate_limit_headers, enforce_rate_limit

router = APIRouter(prefix="/posts", tags=["posts"])

def _serialize_post(
    post: Post,
    *,
    comments_count: int = 0,
    likes_count: int = 0,
    liked_by_me: bool = False,
) -> PostOut:
    payload = PostOut.model_validate(post, from_attributes=True)
    payload.image_url = f"/api/media/{post.image_media_id}" if post.image_media_id else None
    payload.comments_count = comments_count
    payload.likes = likes_count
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


async def _like_counts_by_post(db: AsyncSession, post_ids: list[int]) -> dict[int, int]:
    if not post_ids:
        return {}
    result = await db.execute(
        select(PostLike.post_id, func.count(PostLike.id))
        .where(PostLike.post_id.in_(post_ids))
        .group_by(PostLike.post_id)
    )
    return {int(post_id): int(count) for post_id, count in result.all()}


async def serialize_posts_with_flags(
    db: AsyncSession,
    posts: list[Post],
    viewer: Optional[User] = None,
) -> list[PostOut]:
    post_ids = [post.id for post in posts]
    comment_counts = await _comment_counts_by_post(db, post_ids)
    like_counts = await _like_counts_by_post(db, post_ids)
    liked_ids = await _liked_post_ids(db, post_ids, viewer)
    return [
        _serialize_post(
            post,
            comments_count=comment_counts.get(post.id, 0),
            likes_count=like_counts.get(post.id, 0),
            liked_by_me=post.id in liked_ids,
        )
        for post in posts
    ]


@router.get("/", response_model=Page[PostOut])
async def get_feed(
    cursor: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    query = (
        select(Post)
        .options(selectinload(Post.author))
        .where(Post.is_published.is_(True))
    )
    decoded = decode_cursor(cursor)
    if decoded:
        created_at, item_id = decoded
        query = query.where(
            or_(Post.created_at < created_at, and_(Post.created_at == created_at, Post.id < item_id))
        )
    result = await db.execute(query.order_by(Post.created_at.desc(), Post.id.desc()).limit(limit + 1))
    rows = list(result.scalars().all())
    has_more = len(rows) > limit
    posts = rows[:limit]
    items = await serialize_posts_with_flags(db, posts, current_user)
    next_cursor = encode_cursor(posts[-1].created_at, posts[-1].id) if has_more and posts else None
    return Page(items=items, next_cursor=next_cursor)


@router.post("/", response_model=PostOut, status_code=201)
async def create_post(
    data: PostCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    media = await get_owned_ready_media(
        db,
        data.image_id,
        owner_id=current_user.id,
        kind="post",
    )

    post = Post(
        author_id=current_user.id,
        title=(data.title or "").strip() or None,
        content=data.content.strip(),
        image_media_id=media.id if media else None,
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
    db: AsyncSession = Depends(get_db),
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
            fail_closed=True,
        ),
    )
    media = await create_media_from_upload(
        db,
        request.app.state.storage,
        owner=current_user,
        kind="post",
        file=file,
        max_bytes=settings.MAX_POST_IMAGE_UPLOAD_BYTES,
    )
    return {"media_id": media.id, "url": f"/api/media/{media.id}"}


@router.get("/{post_id}", response_model=PostDetail)
async def get_post(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    result = await db.execute(
        select(Post)
        .options(selectinload(Post.author))
        .where(Post.id == post_id, Post.is_published.is_(True))
    )
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    payload = (await serialize_posts_with_flags(db, [post], current_user))[0]
    return PostDetail(**payload.model_dump())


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
    if "image_id" in data.model_fields_set and data.image_id != post.image_media_id:
        media = await get_owned_ready_media(
            db,
            data.image_id,
            owner_id=current_user.id,
            kind="post",
        )
        if post.image_media_id:
            old_result = await db.execute(
                select(MediaObject).where(MediaObject.id == post.image_media_id)
            )
            mark_media_delete_pending(old_result.scalar_one_or_none())
        post.image_media_id = media.id if media else None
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
    if post.image_media_id:
        old_result = await db.execute(select(MediaObject).where(MediaObject.id == post.image_media_id))
        mark_media_delete_pending(old_result.scalar_one_or_none())
    await db.delete(post)


async def _locked_post(db: AsyncSession, post_id: int) -> Post:
    result = await db.execute(
        select(Post)
        .where(Post.id == post_id, Post.is_published.is_(True))
        .with_for_update()
    )
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


async def _post_likes_count(db: AsyncSession, post_id: int) -> int:
    return int(
        (await db.execute(select(func.count(PostLike.id)).where(PostLike.post_id == post_id))).scalar_one()
        or 0
    )


@router.put("/{post_id}/like", status_code=200)
async def like_post(
    post_id: int,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    apply_rate_limit_headers(
        response,
        await enforce_rate_limit(
            request,
            scope="posts:like",
            key=str(current_user.id),
            limit=60,
            window_seconds=60,
            fail_closed=True,
        ),
    )
    post = await _locked_post(db, post_id)

    existing = await db.execute(
        select(PostLike).where(PostLike.post_id == post_id, PostLike.user_id == current_user.id)
    )
    if existing.scalar_one_or_none() is None:
        db.add(PostLike(post_id=post_id, user_id=current_user.id))
        if post.author_id != current_user.id:
            author_result = await db.execute(
                select(User).where(User.id == post.author_id).with_for_update()
            )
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
                dedupe_key=f"like:{post.id}:{current_user.id}",
            )
        await db.flush()
    return {"liked": True, "likes": await _post_likes_count(db, post_id)}


@router.delete("/{post_id}/like", status_code=200)
async def unlike_post(
    post_id: int,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    apply_rate_limit_headers(
        response,
        await enforce_rate_limit(
            request,
            scope="posts:like",
            key=str(current_user.id),
            limit=60,
            window_seconds=60,
            fail_closed=True,
        ),
    )
    post = await _locked_post(db, post_id)
    result = await db.execute(
        select(PostLike).where(PostLike.post_id == post_id, PostLike.user_id == current_user.id)
    )
    like = result.scalar_one_or_none()
    if like:
        await db.delete(like)
        if post.author_id != current_user.id:
            author_result = await db.execute(
                select(User).where(User.id == post.author_id).with_for_update()
            )
            author = author_result.scalar_one_or_none()
            if author:
                author.reputation = max(author.reputation - 2, 0)
        await db.flush()
    return {"liked": False, "likes": await _post_likes_count(db, post_id)}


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


@router.get("/{post_id}/comments", response_model=Page[CommentOut])
async def get_comments(
    post_id: int,
    cursor: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    post_exists = await db.execute(select(Post.id).where(Post.id == post_id, Post.is_published.is_(True)))
    if not post_exists.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Post not found")

    query = (
        select(Comment)
        .options(selectinload(Comment.author))
        .where(Comment.post_id == post_id, Comment.is_deleted.is_(False))
    )
    decoded = decode_cursor(cursor)
    if decoded:
        created_at, item_id = decoded
        query = query.where(
            or_(Comment.created_at > created_at, and_(Comment.created_at == created_at, Comment.id > item_id))
        )
    result = await db.execute(query.order_by(Comment.created_at, Comment.id).limit(limit + 1))
    rows = list(result.scalars().all())
    has_more = len(rows) > limit
    comments = rows[:limit]
    return Page(
        items=[CommentOut.model_validate(comment, from_attributes=True) for comment in comments],
        next_cursor=encode_cursor(comments[-1].created_at, comments[-1].id) if has_more and comments else None,
    )
