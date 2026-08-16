from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.database import close_database, get_session_local
from app.models.media import MediaObject
from app.models.message import Message
from app.models.post import Post
from app.models.user import User
from app.services.media import _decode_and_sanitize
from app.services.storage import ObjectStorage, build_default_storage


async def _set_admin(username: str, *, grant: bool) -> None:
    async with get_session_local()() as db:
        result = await db.execute(select(User).where(User.username == username.strip().lower()))
        user = result.scalar_one_or_none()
        if not user:
            raise SystemExit(f"User @{username} was not found")
        if not user.is_active or user.deleted_at is not None:
            raise SystemExit("Admin rights cannot be changed for an inactive or deleted account")
        if user.is_admin == grant:
            print(f"@{user.username} is already {'an admin' if grant else 'not an admin'}")
            return
        user.is_admin = grant
        await db.commit()
        print(f"Admin rights {'granted to' if grant else 'revoked from'} @{user.username}")


def _legacy_path(kind: str, url: str, room_id: int | None = None) -> Path | None:
    if kind == "avatar" and url.startswith("/api/media/avatars/"):
        candidate = settings.media_path / "avatars" / url.rsplit("/", 1)[-1]
        root = settings.media_path
    elif kind == "post" and url.startswith("/api/media/posts/"):
        candidate = settings.media_path / "posts" / url.rsplit("/", 1)[-1]
        root = settings.media_path
    elif kind == "chat" and room_id and url.startswith(f"/api/chat/rooms/{room_id}/images/"):
        candidate = settings.private_media_path / "chat" / str(room_id) / url.rsplit("/", 1)[-1]
        root = settings.private_media_path
    else:
        return None
    resolved = candidate.resolve()
    resolved_root = root.resolve()
    if resolved_root not in resolved.parents:
        return None
    return resolved


async def _verify_object(storage, key: str, expected_size: int) -> bool:
    stored = await storage.stream(key)
    size = 0
    async for chunk in stored.body:
        size += len(chunk)
    return size == expected_size


async def _legacy_records(db: AsyncSession) -> list[tuple]:
    users = list(
        (await db.execute(text("SELECT id, avatar_url, avatar_media_id FROM users WHERE avatar_url IS NOT NULL"))).all()
    )
    posts = list(
        (await db.execute(text("SELECT id, author_id, image_url, image_media_id FROM posts WHERE image_url IS NOT NULL"))).all()
    )
    messages = list(
        (
            await db.execute(
                text(
                    "SELECT id, sender_id, room_id, image_url, image_media_id "
                    "FROM messages WHERE image_url IS NOT NULL"
                )
            )
        ).all()
    )
    return (
        [("avatar", User, row.id, row.avatar_url, row.id, None, row.avatar_media_id) for row in users]
        + [("post", Post, row.id, row.image_url, row.author_id, None, row.image_media_id) for row in posts]
        + [
            ("chat", Message, row.id, row.image_url, row.sender_id, row.room_id, row.image_media_id)
            for row in messages
        ]
    )


async def _clear_legacy_url(db: AsyncSession, kind: str, entity_id: int) -> None:
    statement = {
        "avatar": text("UPDATE users SET avatar_url = NULL WHERE id = :id"),
        "post": text("UPDATE posts SET image_url = NULL WHERE id = :id"),
        "chat": text("UPDATE messages SET image_url = NULL WHERE id = :id"),
    }[kind]
    await db.execute(statement, {"id": entity_id})


async def _verify_existing_media(
    db: AsyncSession,
    storage: ObjectStorage,
    *,
    kind: str,
    entity_id: int,
    owner_id: int,
    media_id: str,
    dry_run: bool,
) -> None:
    media = await db.get(MediaObject, media_id)
    if (
        media is None
        or media.status != "ready"
        or media.kind != kind
        or media.owner_id != owner_id
    ):
        raise RuntimeError("existing media attachment is missing or invalid")
    if not await _verify_object(storage, media.s3_key, media.size_bytes):
        raise RuntimeError("existing S3 object verification failed")
    if dry_run:
        print(f"WOULD VERIFY {kind} media:{media_id}")
        return
    await _clear_legacy_url(db, kind, entity_id)
    await db.commit()
    print(f"VERIFIED {kind} media:{media_id}")


async def _attach_imported_media(
    db: AsyncSession,
    *,
    kind: str,
    entity_type,
    entity_id: int,
    media: MediaObject,
) -> None:
    db.add(media)
    entity = await db.get(entity_type, entity_id)
    if entity is None:
        raise RuntimeError("Attachment row disappeared during import")
    if kind == "avatar":
        entity.avatar_media_id = media.id
    else:
        entity.image_media_id = media.id
    await _clear_legacy_url(db, kind, entity_id)
    await db.commit()


async def _import_legacy_record(
    db: AsyncSession,
    storage: ObjectStorage,
    record: tuple,
    *,
    dry_run: bool,
) -> str:
    kind, entity_type, entity_id, url, owner_id, room_id, existing_media_id = record
    try:
        if existing_media_id:
            await _verify_existing_media(
                db,
                storage,
                kind=kind,
                entity_id=entity_id,
                owner_id=owner_id,
                media_id=str(existing_media_id),
                dry_run=dry_run,
            )
            return "skipped"

        source = _legacy_path(kind, url, room_id)
        if source is None or not source.is_file():
            raise ValueError("source file is missing or unsafe")
        max_bytes = {
            "avatar": settings.MAX_AVATAR_UPLOAD_BYTES,
            "post": settings.MAX_POST_IMAGE_UPLOAD_BYTES,
            "chat": settings.MAX_CHAT_IMAGE_UPLOAD_BYTES,
        }[kind]
        if source.stat().st_size > max_bytes:
            raise ValueError(f"source exceeds the {max_bytes}-byte limit")
        payload, content_type, extension, metadata = await asyncio.to_thread(
            _decode_and_sanitize, source.read_bytes()
        )
        if dry_run:
            print(f"WOULD IMPORT {kind} {source} as {content_type} ({len(payload)} bytes)")
            return "imported"

        media_id = str(uuid4())
        key = f"{kind}/{owner_id}/{media_id}.{extension}"
        await storage.put(key, payload, content_type)
        try:
            if not await _verify_object(storage, key, len(payload)):
                raise RuntimeError("S3 verification failed")
            await _attach_imported_media(
                db,
                kind=kind,
                entity_type=entity_type,
                entity_id=entity_id,
                media=MediaObject(
                    id=media_id,
                    owner_id=owner_id,
                    kind=kind,
                    s3_key=key,
                    content_type=content_type,
                    size_bytes=len(payload),
                    status="ready",
                    attachment_metadata=metadata,
                ),
            )
        except Exception:
            await db.rollback()
            try:
                await storage.delete(key)
            except Exception:
                print(f"WARN cleanup failed for {key}; remove it manually after verification")
            raise
        print(f"IMPORTED {kind} {source} -> {key}")
        return "imported"
    except Exception as exc:
        await db.rollback()
        print(f"FAIL {kind} {url}: {exc}")
        return "failed"


async def _import_legacy_media(*, dry_run: bool) -> None:
    storage = build_default_storage()
    imported = skipped = failed = 0
    try:
        async with get_session_local()() as db:
            for record in await _legacy_records(db):
                status = await _import_legacy_record(db, storage, record, dry_run=dry_run)
                if status == "imported":
                    imported += 1
                elif status == "skipped":
                    skipped += 1
                else:
                    failed += 1
    finally:
        await storage.close()
        await close_database()
    print(f"Summary: imported={imported} skipped={skipped} failed={failed} dry_run={dry_run}")
    if failed:
        raise SystemExit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("admin")
    admin_actions = admin.add_subparsers(dest="admin_action", required=True)
    for action in ("grant", "revoke"):
        action_parser = admin_actions.add_parser(action)
        action_parser.add_argument("--username", required=True)
    media = commands.add_parser("media")
    media_actions = media.add_subparsers(dest="media_action", required=True)
    media_import = media_actions.add_parser("import")
    media_import.add_argument("--dry-run", action="store_true")
    return parser


async def _run(args: argparse.Namespace) -> None:
    if args.command == "admin":
        try:
            await _set_admin(args.username, grant=args.admin_action == "grant")
        finally:
            await close_database()
        return
    if args.command == "media" and args.media_action == "import":
        await _import_legacy_media(dry_run=args.dry_run)


def main() -> None:
    asyncio.run(_run(build_parser().parse_args()))


if __name__ == "__main__":
    main()
