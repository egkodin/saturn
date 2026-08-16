from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import get_optional_current_user
from app.db.database import get_db
from app.models.post import Post
from app.models.user import User
from app.schemas.auth import UserPublic
from app.schemas.search import SearchResponse
from app.routers.posts import serialize_posts_with_flags
from app.services.rate_limit import enforce_rate_limit, get_client_ip

router = APIRouter(prefix="/search", tags=["search"])


@router.get("/", response_model=SearchResponse)
async def search_everything(
    request: Request,
    q: str = Query(..., min_length=1, max_length=80),
    limit: int = Query(5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    query = q.strip()
    if not query:
        raise HTTPException(status_code=422, detail="Search query is required")
    await enforce_rate_limit(
        request,
        scope="search",
        key=str(current_user.id) if current_user else get_client_ip(request),
        limit=30,
        window_seconds=60,
        fail_closed=False,
    )
    term = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    users_result = await db.execute(
        select(
            User,
            select(func.count(Post.id))
            .where(Post.author_id == User.id, Post.is_published.is_(True))
            .correlate(User)
            .scalar_subquery()
            .label("posts_count"),
        )
        .where(
            User.deleted_at.is_(None),
            User.is_active.is_(True),
            or_(
                User.username.ilike(term, escape="\\"),
                User.display_name.ilike(term, escape="\\"),
                User.bio.ilike(term, escape="\\"),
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
            or_(Post.title.ilike(term, escape="\\"), Post.content.ilike(term, escape="\\")),
        )
        .order_by(Post.created_at.desc())
        .limit(limit)
    )
    posts = posts_result.scalars().all()
    users = []
    for user, posts_count in users_result.all():
        payload = UserPublic.model_validate(user, from_attributes=True)
        payload.posts_count = int(posts_count or 0)
        payload.avatar_url = f"/api/media/{user.avatar_media_id}" if user.avatar_media_id else None
        users.append(payload)
    return SearchResponse(
        query=query,
        users=users,
        posts=await serialize_posts_with_flags(db, posts, current_user),
    )
