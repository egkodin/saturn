from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import get_optional_current_user
from app.db.database import get_db
from app.models.post import Post
from app.models.user import User
from app.schemas.auth import UserPublic
from app.schemas.post import PostOut
from app.schemas.search import SearchResponse

router = APIRouter(prefix="/search", tags=["search"])


def _serialize_post(post: Post, viewer: Optional[User]) -> PostOut:
    payload = PostOut.model_validate(post, from_attributes=True)
    payload.comments_count = sum(1 for comment in post.comments if not comment.is_deleted)
    if viewer:
        payload.liked_by_me = any(like.user_id == viewer.id for like in post.post_likes)
    return payload


@router.get("/", response_model=SearchResponse)
async def search_everything(
    q: str = Query(..., min_length=1, max_length=80),
    limit: int = Query(5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    term = f"%{q.strip()}%"
    users_result = await db.execute(
        select(User)
        .where(
            or_(
                User.username.ilike(term),
                User.display_name.ilike(term),
                User.bio.ilike(term),
            )
        )
        .limit(limit)
    )
    posts_result = await db.execute(
        select(Post)
        .options(
            selectinload(Post.author),
            selectinload(Post.comments),
            selectinload(Post.post_likes),
        )
        .where(
            Post.is_published.is_(True),
            or_(Post.title.ilike(term), Post.content.ilike(term)),
        )
        .order_by(Post.created_at.desc())
        .limit(limit)
    )
    return SearchResponse(
        query=q.strip(),
        users=[UserPublic.model_validate(user, from_attributes=True) for user in users_result.scalars().all()],
        posts=[_serialize_post(post, current_user) for post in posts_result.scalars().all()],
    )
