from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_optional_current_user
from app.db.database import get_db
from app.models.media import MediaObject
from app.models.message import ChatRoomMember, Message, MessageDeletion
from app.models.post import Post
from app.models.user import User
from app.services.storage import StorageUnavailable


router = APIRouter(prefix="/media", tags=["media"])


@router.get("/{media_id}")
async def get_media(
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    result = await db.execute(
        select(MediaObject).where(MediaObject.id == str(media_id), MediaObject.status == "ready")
    )
    media = result.scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=404, detail="Media not found")

    if media.kind == "avatar":
        attached = await db.execute(select(User.id).where(User.avatar_media_id == media.id))
    elif media.kind == "post":
        attached = await db.execute(
            select(Post.id).where(Post.image_media_id == media.id, Post.is_published.is_(True))
        )
    else:
        if current_user is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        attached = await db.execute(
            select(Message.id)
            .join(
                ChatRoomMember,
                (ChatRoomMember.room_id == Message.room_id)
                & (ChatRoomMember.user_id == current_user.id)
                & (ChatRoomMember.joined_at <= Message.created_at),
            )
            .outerjoin(
                MessageDeletion,
                (MessageDeletion.message_id == Message.id)
                & (MessageDeletion.user_id == current_user.id),
            )
            .where(
                Message.image_media_id == media.id,
                Message.deleted_for_all_at.is_(None),
                MessageDeletion.id.is_(None),
            )
        )
    if attached.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Media not found")

    try:
        stored = await request.app.state.storage.stream(media.s3_key)
    except StorageUnavailable as exc:
        raise HTTPException(status_code=503, detail="Media storage is unavailable") from exc
    return StreamingResponse(
        stored.body,
        media_type=stored.content_type,
        headers={
            "Content-Length": str(stored.size),
            "Cache-Control": "private, max-age=300" if media.kind == "chat" else "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )
