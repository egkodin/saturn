from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import get_current_user, get_optional_current_user
from app.db.database import get_db
from app.models.notification import NotificationType
from app.models.post import Comment, Post, PostLike
from app.models.user import User
from app.schemas.post import CommentCreate, CommentOut, PostCreate, PostDetail, PostOut, PostUpdate
from app.services.notifications import create_notification

router = APIRouter(prefix="/posts", tags=["posts"])


def _serialize_post(post: Post, viewer: User | None = None) -> PostOut:
    payload = PostOut.model_validate(post, from_attributes=True)
    payload.comments_count = len(post.comments)
    if viewer:
        payload.liked_by_me = any(like.user_id == viewer.id for like in post.post_likes)
    return payload


@router.get("/", response_model=list[PostOut])
async def get_feed(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    result = await db.execute(
        select(Post)
        .options(
            selectinload(Post.author),
            selectinload(Post.comments),
            selectinload(Post.post_likes),
        )
        .where(Post.is_published.is_(True))
        .order_by(desc(Post.created_at))
        .offset(skip)
        .limit(limit)
    )
    posts = result.scalars().all()
    return [_serialize_post(post, current_user) for post in posts]


@router.post("/", response_model=PostOut, status_code=201)
async def create_post(
    data: PostCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    post = Post(
        author_id=current_user.id,
        title=(data.title or "").strip() or None,
        content=data.content.strip(),
        ai_assisted=data.ai_assisted,
        human_contribution=data.human_contribution,
        ai_contribution=data.ai_contribution,
        ai_model=data.ai_model,
    )
    db.add(post)
    await db.flush()
    await db.refresh(post, ["author", "comments", "post_likes"])
    return _serialize_post(post, current_user)


@router.get("/{post_id}", response_model=PostDetail)
async def get_post(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    result = await db.execute(
        select(Post)
        .options(
            selectinload(Post.author),
            selectinload(Post.comments).selectinload(Comment.author),
            selectinload(Post.post_likes),
        )
        .where(Post.id == post_id)
    )
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    payload = PostDetail.model_validate(post, from_attributes=True)
    payload.comments_count = len(post.comments)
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
        .options(selectinload(Post.author), selectinload(Post.comments), selectinload(Post.post_likes))
        .where(Post.id == post_id)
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
    db.add(post)
    await db.flush()
    await db.refresh(post, ["author", "comments", "post_likes"])
    return _serialize_post(post, current_user)


@router.delete("/{post_id}", status_code=204)
async def delete_post(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Post).where(Post.id == post_id))
    post = result.scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    if post.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your post")
    await db.delete(post)


@router.post("/{post_id}/like", status_code=200)
async def toggle_like(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Post).where(Post.id == post_id))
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
                    link=f"/feed?post={post.id}",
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
    result = await db.execute(select(Post).where(Post.id == post_id))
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
            link=f"/feed?post={post.id}",
        )
    return comment


@router.get("/{post_id}/comments", response_model=list[CommentOut])
async def get_comments(post_id: int, db: AsyncSession = Depends(get_db)):
    post_exists = await db.execute(select(Post.id).where(Post.id == post_id))
    if not post_exists.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Post not found")

    result = await db.execute(
        select(Comment)
        .options(selectinload(Comment.author))
        .where(Comment.post_id == post_id)
        .order_by(Comment.created_at)
    )
    return result.scalars().all()
