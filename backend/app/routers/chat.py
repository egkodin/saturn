from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Set
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import (
    get_current_user,
    get_current_user_ws,
    get_websocket_token,
    require_valid_websocket_origin,
)
from app.db.database import get_db, get_session_local
from app.models.message import ChatRoom, ChatRoomMember, Message, MessageDeletion
from app.models.notification import NotificationType
from app.models.user import User
from app.schemas.auth import UserPublic
from app.schemas.chat import MessageOut, RoomCreate, RoomMembersAdd, RoomOut, RoomUpdate
from app.services.notifications import create_notification
from app.services.rate_limit import apply_rate_limit_headers, enforce_rate_limit
from app.services.security_state import SecurityStateUnavailable
from app.services.uploads import save_limited_upload

router = APIRouter(prefix="/chat", tags=["chat"])
security_logger = get_logger("app.security")

ALLOWED_CHAT_IMAGE_TYPES = {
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


def _serialize_message(message: Message) -> dict:
    deleted_for_all = message.deleted_for_all_at is not None
    sender = UserPublic.model_validate(message.sender, from_attributes=True).model_dump(mode="json")
    return {
        "id": message.id,
        "room_id": message.room_id,
        "content": "" if deleted_for_all else message.content,
        "image_url": None if deleted_for_all else message.image_url,
        "deleted_for_all": deleted_for_all,
        "sender": sender,
        "is_read": message.is_read,
        "created_at": message.created_at.isoformat(),
    }


def _resolve_chat_image_path(image_url: Optional[str], room_id: int):
    if not image_url or not image_url.startswith(f"/api/chat/rooms/{room_id}/images/"):
        return None
    filename = image_url.rsplit("/", 1)[-1]
    candidate = (settings.private_media_path / "chat" / str(room_id) / filename).resolve()
    private_root = settings.private_media_path.resolve()
    if private_root in candidate.parents or candidate == private_root:
        return candidate
    return None


def _chat_private_dir(*parts: str) -> Path:
    return settings.private_media_path.joinpath("chat", *parts)


def _resolve_chat_temp_upload_path(upload_token: str, user_id: int, room_id: int) -> Optional[Path]:
    safe_token = upload_token.strip()
    if not safe_token or "/" in safe_token or "\\" in safe_token or ".." in safe_token:
        return None
    if not safe_token.startswith(f"{room_id}-"):
        return None
    candidate = (_chat_private_dir("tmp", str(user_id), safe_token)).resolve()
    private_root = settings.private_media_path.resolve()
    if private_root in candidate.parents:
        return candidate
    return None


def _cleanup_expired_temp_chat_uploads(user_id: int, max_deletions: int = 100) -> None:
    temp_root = _chat_private_dir("tmp", str(user_id))
    if not temp_root.exists():
        return
    now_ts = datetime.now(timezone.utc).timestamp()
    ttl = settings.CHAT_TEMP_UPLOAD_TTL_SECONDS
    removed = 0
    for file_path in temp_root.iterdir():
        try:
            if not file_path.is_file():
                continue
            if now_ts - file_path.stat().st_mtime > ttl:
                file_path.unlink(missing_ok=True)
                removed += 1
                if removed >= max_deletions:
                    break
        except OSError:
            continue


class ConnectionManager:
    def __init__(self):
        self.rooms: Dict[int, Set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, room_id: int):
        await websocket.accept()
        self.rooms.setdefault(room_id, set()).add(websocket)

    def disconnect(self, websocket: WebSocket, room_id: int):
        if room_id in self.rooms:
            self.rooms[room_id].discard(websocket)
            if not self.rooms[room_id]:
                self.rooms.pop(room_id, None)

    async def broadcast(self, room_id: int, message: dict):
        dead = set()
        for ws in self.rooms.get(room_id, set()):
            try:
                await ws.send_text(json.dumps(message))
            except Exception:
                dead.add(ws)
        for ws in dead:
            self.disconnect(ws, room_id)


manager = ConnectionManager()


def _serialize_room(room: ChatRoom) -> RoomOut:
    payload = RoomOut.model_validate(room, from_attributes=True)
    payload.member_count = len(room.members)
    payload.member_usernames = [
        member.user.username
        for member in room.members
        if getattr(member, "user", None) and member.user.username
    ]
    return payload


def _room_owner_id(room: ChatRoom) -> Optional[int]:
    if not room.members:
        return None
    owner = min(
        room.members,
        key=lambda member: (
            member.joined_at or datetime.min.replace(tzinfo=timezone.utc),
            member.id or 0,
        ),
    )
    return owner.user_id


def _require_room_owner(room: ChatRoom, user_id: int) -> None:
    if _room_owner_id(room) != user_id:
        raise HTTPException(status_code=403, detail="Only the room owner can change members or settings")


async def _resolve_usernames_to_users(
    db: AsyncSession,
    usernames: list[str],
    *,
    current_user_id: int,
) -> list[User]:
    normalized = [username.strip().lstrip("@").lower() for username in usernames if username.strip()]
    normalized = list(dict.fromkeys(normalized))
    if not normalized:
        return []

    result = await db.execute(
        select(User)
        .where(User.username.in_(normalized), User.is_active.is_(True))
    )
    users = result.scalars().all()
    by_username = {user.username: user for user in users}
    missing = [username for username in normalized if username not in by_username]
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown usernames: {', '.join(missing)}")

    return [user for user in users if user.id != current_user_id]


async def _require_room_membership(
    db: AsyncSession,
    room_id: int,
    user_id: int,
) -> ChatRoom:
    room_result = await db.execute(
        select(ChatRoom)
        .options(selectinload(ChatRoom.members).selectinload(ChatRoomMember.user))
        .where(ChatRoom.id == room_id)
    )
    room = room_result.scalar_one_or_none()
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    membership_result = await db.execute(
        select(ChatRoomMember).where(
            ChatRoomMember.room_id == room_id,
            ChatRoomMember.user_id == user_id,
        )
    )
    if not membership_result.scalar_one_or_none():
        raise HTTPException(status_code=403, detail="Not a member of this room")
    return room


@router.post("/rooms", response_model=RoomOut, status_code=201)
async def create_room(
    data: RoomCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    invited_users = await _resolve_usernames_to_users(
        db,
        data.member_usernames,
        current_user_id=current_user.id,
    )
    member_ids = [user.id for user in invited_users]
    if not (member_ids or (data.name and data.name.strip())):
        raise HTTPException(status_code=400, detail="Provide a room name or at least one member")

    is_direct = len(member_ids) == 1 and not (data.name or "").strip()
    room_name = (data.name or "").strip() or None
    if is_direct and room_name is None:
        room_name = "Личный чат"

    room = ChatRoom(name=room_name, is_direct=is_direct)
    db.add(room)
    await db.flush()

    db.add(ChatRoomMember(room_id=room.id, user_id=current_user.id))
    for uid in member_ids:
        db.add(ChatRoomMember(room_id=room.id, user_id=uid))

    await db.flush()

    for invited_user in invited_users:
        await create_notification(
            db,
            user_id=invited_user.id,
            type=NotificationType.chat,
            title="Новая комната",
            body=f"@{current_user.username} добавил тебя в чат",
            link="/chat",
        )
    refreshed_room_result = await db.execute(
        select(ChatRoom)
        .options(selectinload(ChatRoom.members).selectinload(ChatRoomMember.user))
        .where(ChatRoom.id == room.id)
    )
    return _serialize_room(refreshed_room_result.scalar_one())


@router.get("/rooms", response_model=list[RoomOut])
async def get_my_rooms(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(ChatRoom)
        .options(selectinload(ChatRoom.members).selectinload(ChatRoomMember.user))
        .join(ChatRoomMember, ChatRoom.id == ChatRoomMember.room_id)
        .where(ChatRoomMember.user_id == current_user.id)
        .order_by(desc(ChatRoom.created_at))
    )
    rooms = result.scalars().unique().all()
    return [_serialize_room(room) for room in rooms]


@router.post("/rooms/{room_id}/members", response_model=RoomOut)
async def add_room_members(
    room_id: int,
    data: RoomMembersAdd,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = await _require_room_membership(db, room_id, current_user.id)
    if room.is_direct:
        raise HTTPException(status_code=400, detail="Direct rooms cannot be expanded")
    _require_room_owner(room, current_user.id)

    invited_users = await _resolve_usernames_to_users(
        db,
        data.usernames,
        current_user_id=current_user.id,
    )
    existing_member_ids = {member.user_id for member in room.members}
    users_to_add = [user for user in invited_users if user.id not in existing_member_ids]

    for user in users_to_add:
        db.add(ChatRoomMember(room_id=room.id, user_id=user.id))

    if users_to_add:
        room.is_direct = False
        if room.name == "Личный чат":
            room.name = "Групповой чат"
        db.add(room)
        await db.flush()

        for invited_user in users_to_add:
            await create_notification(
                db,
                user_id=invited_user.id,
                type=NotificationType.chat,
                title="Тебя добавили в комнату",
                body=f"@{current_user.username} добавил тебя в чат {room.name or f'#{room.id}'}",
                link="/chat",
            )

    refreshed_room_result = await db.execute(
        select(ChatRoom)
        .options(selectinload(ChatRoom.members).selectinload(ChatRoomMember.user))
        .where(ChatRoom.id == room.id)
    )
    return _serialize_room(refreshed_room_result.scalar_one())


@router.patch("/rooms/{room_id}", response_model=RoomOut)
async def update_room(
    room_id: int,
    data: RoomUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = await _require_room_membership(db, room_id, current_user.id)
    if room.is_direct:
        raise HTTPException(status_code=400, detail="Direct rooms cannot be renamed")
    _require_room_owner(room, current_user.id)

    room.name = data.name.strip()
    if not room.name:
        raise HTTPException(status_code=400, detail="Room name is required")
    db.add(room)
    await db.flush()
    refreshed_room_result = await db.execute(
        select(ChatRoom)
        .options(selectinload(ChatRoom.members).selectinload(ChatRoomMember.user))
        .where(ChatRoom.id == room.id)
    )
    return _serialize_room(refreshed_room_result.scalar_one())


@router.delete("/rooms/{room_id}/leave", status_code=204)
async def leave_room(
    room_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room_result = await db.execute(
        select(ChatRoom)
        .options(selectinload(ChatRoom.members))
        .where(ChatRoom.id == room_id)
    )
    room = room_result.scalar_one_or_none()
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    membership_result = await db.execute(
        select(ChatRoomMember).where(
            ChatRoomMember.room_id == room_id,
            ChatRoomMember.user_id == current_user.id,
        )
    )
    membership = membership_result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this room")

    await db.delete(membership)
    await db.flush()

    remaining_members_result = await db.execute(
        select(ChatRoomMember).where(ChatRoomMember.room_id == room_id)
    )
    remaining_members = remaining_members_result.scalars().all()
    if not remaining_members:
        messages_result = await db.execute(select(Message).where(Message.room_id == room_id))
        for message in messages_result.scalars().all():
            await db.delete(message)
        await db.delete(room)


@router.get("/rooms/{room_id}/messages", response_model=list[MessageOut])
async def get_messages(
    room_id: int,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    member = await db.execute(
        select(ChatRoomMember).where(
            ChatRoomMember.room_id == room_id,
            ChatRoomMember.user_id == current_user.id,
        )
    )
    membership = member.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this room")

    result = await db.execute(
        select(Message)
        .options(selectinload(Message.sender))
        .where(
            Message.room_id == room_id,
            Message.created_at >= membership.joined_at,
            Message.id.not_in(
                select(MessageDeletion.message_id).where(MessageDeletion.user_id == current_user.id)
            ),
        )
        .order_by(desc(Message.created_at))
        .offset(skip)
        .limit(limit)
    )
    msgs = result.scalars().all()
    return [_serialize_message(message) for message in reversed(msgs)]


@router.post("/rooms/{room_id}/images")
async def upload_chat_image(
    room_id: int,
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
            scope="upload:chat-image",
            key=str(current_user.id),
            limit=20,
            window_seconds=10 * 60,
            fail_closed=True,
        ),
    )
    await _require_room_membership(db, room_id, current_user.id)

    if file.content_type not in ALLOWED_CHAT_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Поддерживаются только JPG, PNG, WEBP и GIF")

    _cleanup_expired_temp_chat_uploads(current_user.id)
    temp_dir = _chat_private_dir("tmp", str(current_user.id))

    extension = ALLOWED_CHAT_IMAGE_TYPES[file.content_type]
    upload_token = f"{room_id}-{uuid4().hex}{extension}"
    destination = temp_dir / upload_token
    await save_limited_upload(
        file,
        destination=destination,
        max_bytes=settings.MAX_CHAT_IMAGE_UPLOAD_BYTES,
        allowed_types=ALLOWED_CHAT_IMAGE_TYPES,
        looks_like_declared_type=_looks_like_declared_image,
        invalid_type_detail="Поддерживаются только JPG, PNG, WEBP и GIF",
        empty_detail="Файл пустой",
        too_large_detail="Изображение слишком большое",
        invalid_format_detail="Файл не похож на выбранный формат изображения",
    )

    return {"upload_token": upload_token}


@router.get("/rooms/{room_id}/images/{filename}")
async def get_chat_image(
    room_id: int,
    filename: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _require_room_membership(db, room_id, current_user.id)
    image_path = _resolve_chat_image_path(f"/api/chat/rooms/{room_id}/images/{filename}", room_id)
    if not image_path or not image_path.exists() or not image_path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(image_path)


@router.delete("/rooms/{room_id}/messages/{message_id}")
async def delete_message(
    room_id: int,
    message_id: int,
    scope: str = Query("me", pattern="^(me|all)$"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _require_room_membership(db, room_id, current_user.id)

    message_result = await db.execute(
        select(Message)
        .options(selectinload(Message.sender))
        .where(Message.id == message_id, Message.room_id == room_id)
    )
    message = message_result.scalar_one_or_none()
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    if scope == "me":
        existing = await db.execute(
            select(MessageDeletion).where(
                MessageDeletion.message_id == message_id,
                MessageDeletion.user_id == current_user.id,
            )
        )
        if not existing.scalar_one_or_none():
            db.add(MessageDeletion(message_id=message_id, user_id=current_user.id))
        return {"status": "deleted", "scope": "me", "message_id": message_id}

    if message.sender_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the sender can delete this message for everyone")

    old_image_path = _resolve_chat_image_path(message.image_url, room_id)
    message.content = ""
    message.image_url = None
    message.deleted_for_all_at = datetime.now(timezone.utc)
    db.add(message)
    await db.flush()

    if old_image_path and old_image_path.exists():
        old_image_path.unlink(missing_ok=True)

    payload = {
        "type": "message_deleted",
        "message_id": message_id,
        "scope": "all",
        "deleted_for_all": True,
    }
    await manager.broadcast(room_id, payload)
    return {"status": "deleted", "scope": "all", "message_id": message_id}


@router.websocket("/ws/{room_id}")
async def websocket_chat(
    websocket: WebSocket,
    room_id: int,
):
    try:
        require_valid_websocket_origin(websocket)
    except HTTPException:
        security_logger.warning("WebSocket origin denied for room=%s client=%s", room_id, websocket.client)
        await websocket.close(code=4003)
        return

    session_factory = getattr(websocket.app.state, "session_local", get_session_local())
    async with session_factory() as db:
        ws_token = get_websocket_token(websocket)
        if not ws_token:
            security_logger.warning("WebSocket auth missing for room=%s client=%s", room_id, websocket.client)
            await websocket.close(code=4001)
            return

        user = await get_current_user_ws(ws_token, db, websocket.app.state.security_state)
        if not user:
            security_logger.warning("WebSocket auth failed for room=%s client=%s", room_id, websocket.client)
            await websocket.close(code=4001)
            return

        member = await db.execute(
            select(ChatRoomMember).where(
                ChatRoomMember.room_id == room_id,
                ChatRoomMember.user_id == user.id,
            )
        )
        if not member.scalar_one_or_none():
            security_logger.warning("WebSocket membership denied room=%s user_id=%s", room_id, user.id)
            await websocket.close(code=4003)
            return

    await manager.connect(websocket, room_id)

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"error": "Invalid message payload"}))
                continue

            content_value = data.get("content", "")
            content = content_value.strip() if isinstance(content_value, str) else ""
            image_url = data.get("image_url", "")
            image_url = image_url.strip() if isinstance(image_url, str) else ""
            if not content and not image_url:
                continue
            if len(content) > 2000:
                await websocket.send_text(json.dumps({"error": "Message too long"}))
                continue
            if image_url and not image_url.startswith(f"/api/chat/rooms/{room_id}/images/"):
                await websocket.send_text(json.dumps({"error": "Invalid image attachment"}))
                continue
            try:
                rate_limit = await websocket.app.state.security_state.consume_rate_limit(
                    scope="chat:ws-message",
                    key=f"{user.id}:{room_id}",
                    limit=60,
                    window_seconds=60,
                )
            except SecurityStateUnavailable:
                security_logger.warning("WebSocket rate limiter unavailable room=%s user_id=%s", room_id, user.id)
                await websocket.close(code=1011)
                return
            if not rate_limit.allowed:
                await websocket.send_text(
                    json.dumps({"error": "Too many messages", "retry_after": rate_limit.retry_after})
                )
                continue

            async with session_factory() as db:
                final_image_url = None
                temp_upload_path = None
                if image_url:
                    upload_token = image_url.rsplit("/", 1)[-1]
                    temp_upload_path = _resolve_chat_temp_upload_path(upload_token, user.id, room_id)
                    if not temp_upload_path or not temp_upload_path.exists():
                        await websocket.send_text(json.dumps({"error": "Image upload expired. Please upload it again."}))
                        continue
                    final_dir = _chat_private_dir(str(room_id))
                    final_dir.mkdir(parents=True, exist_ok=True)
                    final_filename = f"{user.id}-{uuid4().hex}{temp_upload_path.suffix}"
                    final_path = final_dir / final_filename
                    temp_upload_path.replace(final_path)
                    final_image_url = f"/api/chat/rooms/{room_id}/images/{final_filename}"

                msg = Message(room_id=room_id, sender_id=user.id, content=content, image_url=final_image_url)
                db.add(msg)
                await db.flush()
                await db.refresh(msg, ["sender"])

                member_result = await db.execute(
                    select(ChatRoomMember.user_id).where(
                        ChatRoomMember.room_id == room_id,
                        ChatRoomMember.user_id != user.id,
                    )
                )
                recipient_ids = member_result.scalars().all()
                for recipient_id in recipient_ids:
                    await create_notification(
                        db,
                        user_id=recipient_id,
                        type=NotificationType.chat,
                        title="Новое сообщение",
                        body=f"@{user.username}: {content[:80] if content else 'изображение'}",
                        link="/chat",
                    )

                payload = _serialize_message(msg)
                await db.commit()

            await manager.broadcast(room_id, payload)

    except WebSocketDisconnect:
        manager.disconnect(websocket, room_id)
