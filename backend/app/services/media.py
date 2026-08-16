from __future__ import annotations

import asyncio
import io
import warnings
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.media import MediaObject
from app.models.message import Message
from app.models.post import Post
from app.models.user import User
from app.services.storage import ObjectStorage, StorageUnavailable


MediaKind = Literal["avatar", "post", "chat"]
FORMAT_DETAILS = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}


async def _read_upload(file: UploadFile, max_bytes: int) -> bytes:
    payload = bytearray()
    while chunk := await file.read(64 * 1024):
        payload.extend(chunk)
        if len(payload) > max_bytes:
            raise HTTPException(status_code=413, detail="Image is too large")
    if not payload:
        raise HTTPException(status_code=400, detail="Image is empty")
    return bytes(payload)


def _inspect_image(payload: bytes) -> tuple[str, int, int]:
    with Image.open(io.BytesIO(payload)) as probe:
        detected_format = probe.format
        width, height = probe.size
        probe.verify()
    if detected_format not in FORMAT_DETAILS:
        raise HTTPException(status_code=400, detail="Only JPEG, PNG and WebP images are supported")
    if width > settings.MAX_IMAGE_DIMENSION or height > settings.MAX_IMAGE_DIMENSION:
        raise HTTPException(status_code=400, detail="Image dimensions exceed 8000×8000")
    if width * height > settings.MAX_IMAGE_PIXELS:
        raise HTTPException(status_code=400, detail="Image exceeds the 25 megapixel limit")
    return detected_format, width, height


def _sanitized_image_bytes(payload: bytes, detected_format: str) -> bytes:
    output = io.BytesIO()
    with Image.open(io.BytesIO(payload)) as image:
        image.load()
        if detected_format == "JPEG":
            if image.mode not in {"RGB", "L"}:
                image = image.convert("RGB")
            image.save(output, format="JPEG", quality=90)
        elif detected_format == "PNG":
            if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA"}:
                image = image.convert("RGBA")
            image.save(output, format="PNG")
        else:
            if image.mode not in {"RGB", "RGBA"}:
                image = image.convert("RGBA")
            image.save(output, format="WEBP", quality=90)
    return output.getvalue()


def _decode_and_sanitize(payload: bytes) -> tuple[bytes, str, str, dict[str, int | str]]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            detected_format, width, height = _inspect_image(payload)
            content_type, extension = FORMAT_DETAILS[detected_format]
            sanitized = _sanitized_image_bytes(payload, detected_format)
            return sanitized, content_type, extension, {
                "width": width,
                "height": height,
                "format": detected_format.lower(),
            }
    except HTTPException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid or unsafe image") from exc


async def create_media_from_upload(
    db: AsyncSession,
    storage: ObjectStorage,
    *,
    owner: User,
    kind: MediaKind,
    file: UploadFile,
    max_bytes: int,
) -> MediaObject:
    if file.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=400, detail="Only JPEG, PNG and WebP images are supported")
    media_id = str(uuid4())
    media = MediaObject(
        id=media_id,
        owner_id=owner.id,
        kind=kind,
        s3_key=f"{kind}/{owner.id}/{media_id}.pending",
        content_type="application/octet-stream",
        status="pending",
    )
    db.add(media)
    await db.commit()

    try:
        raw = await _read_upload(file, max_bytes)
        sanitized, content_type, extension, metadata = await asyncio.to_thread(_decode_and_sanitize, raw)
        media.s3_key = f"{kind}/{owner.id}/{media_id}.{extension}"
        media.content_type = content_type
        media.size_bytes = len(sanitized)
        media.attachment_metadata = metadata
        await storage.put(media.s3_key, sanitized, content_type)
        media.status = "ready"
        db.add(media)
        await db.commit()
        await db.refresh(media)
        return media
    except HTTPException:
        media.status = "failed"
        db.add(media)
        await db.commit()
        raise
    except StorageUnavailable as exc:
        media.status = "failed"
        media.last_error = "storage unavailable"
        db.add(media)
        await db.commit()
        raise HTTPException(status_code=503, detail="Media storage is unavailable") from exc


async def get_owned_ready_media(
    db: AsyncSession,
    media_id: str | None,
    *,
    owner_id: int,
    kind: MediaKind,
) -> MediaObject | None:
    if media_id is None:
        return None
    result = await db.execute(
        select(MediaObject).where(
            MediaObject.id == media_id,
            MediaObject.owner_id == owner_id,
            MediaObject.kind == kind,
            MediaObject.status == "ready",
        )
    )
    media = result.scalar_one_or_none()
    if not media:
        raise HTTPException(status_code=403, detail="Media is unavailable or belongs to another user")
    if kind == "avatar":
        attached = await db.execute(select(User.id).where(User.avatar_media_id == media.id))
    elif kind == "post":
        attached = await db.execute(select(Post.id).where(Post.image_media_id == media.id))
    else:
        attached = await db.execute(select(Message.id).where(Message.image_media_id == media.id))
    if attached.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Media is already attached")
    return media


def mark_media_delete_pending(media: MediaObject | None) -> None:
    if media and media.status not in {"deleted", "delete_pending"}:
        media.status = "delete_pending"
        media.next_attempt_at = datetime.now(timezone.utc)


async def cleanup_media_batch(
    session_factory: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    *,
    batch_size: int = 50,
) -> int:
    now = datetime.now(timezone.utc)
    async with session_factory() as db:
        unattached = (
            ~exists(select(User.id).where(User.avatar_media_id == MediaObject.id))
            & ~exists(select(Post.id).where(Post.image_media_id == MediaObject.id))
            & ~exists(select(Message.id).where(Message.image_media_id == MediaObject.id))
        )
        await db.execute(
            MediaObject.__table__.update()
            .where(
                or_(
                    and_(
                        MediaObject.status.in_(["pending", "failed"]),
                        MediaObject.created_at
                        < now - timedelta(seconds=settings.MEDIA_PENDING_TTL_SECONDS),
                    ),
                    and_(
                        MediaObject.status == "ready",
                        MediaObject.created_at
                        < now - timedelta(seconds=settings.MEDIA_UNATTACHED_TTL_SECONDS),
                    ),
                ),
                unattached,
            )
            .values(status="delete_pending", next_attempt_at=now)
        )
        result = await db.execute(
            select(MediaObject)
            .where(
                MediaObject.status == "delete_pending",
                or_(MediaObject.next_attempt_at.is_(None), MediaObject.next_attempt_at <= now),
            )
            .order_by(MediaObject.created_at)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        rows = list(result.scalars().all())
        for media in rows:
            try:
                await storage.delete(media.s3_key)
                media.status = "deleted"
                media.last_error = None
            except StorageUnavailable:
                media.delete_attempts += 1
                media.last_error = "storage unavailable"
                media.next_attempt_at = now + timedelta(seconds=min(2 ** media.delete_attempts, 3600))
        await db.commit()
        return len(rows)
