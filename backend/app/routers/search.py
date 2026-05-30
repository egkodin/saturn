from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import get_optional_current_user
from app.db.database import get_db
from app.models.post import Post
from app.models.user import User
from app.schemas.auth import UserPublic
from app.schemas.search import SearchResponse
from app.routers.posts import serialize_posts_with_flags

router = APIRouter(prefix="/search", tags=["search"])


@router.get("/", response_model=SearchResponse)
async def search_everything(
    q: str = Query(..., min_length=1, max_length=80),
    limit: int = Query(5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    query = q.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query is required")
    term = f"%{query}%"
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
        )
        .where(
            Post.is_published.is_(True),
            or_(Post.title.ilike(term), Post.content.ilike(term)),
        )
        .order_by(Post.created_at.desc())
        .limit(limit)
    )
    posts = posts_result.scalars().all()
    return SearchResponse(
        query=query,
        users=[UserPublic.model_validate(user, from_attributes=True) for user in users_result.scalars().all()],
        posts=await serialize_posts_with_flags(db, posts, current_user),
    )
