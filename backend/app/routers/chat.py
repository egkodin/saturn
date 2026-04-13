import json
from typing import Dict, Set

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import (
    get_current_user,
    get_current_user_ws,
    get_websocket_token,
)
from app.db.database import get_db, get_session_local
from app.models.message import ChatRoom, ChatRoomMember, Message
from app.models.notification import NotificationType
from app.models.user import User
from app.schemas.chat import MessageOut, RoomCreate, RoomMembersAdd, RoomOut
from app.services.notifications import create_notification

router = APIRouter(prefix="/chat", tags=["chat"])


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
            ChatRoomMember.user_id == current_user.id,
        )
    )
    if not membership_result.scalar_one_or_none():
        raise HTTPException(status_code=403, detail="Not a member of this room")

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
    if not member.scalar_one_or_none():
        raise HTTPException(status_code=403, detail="Not a member of this room")

    result = await db.execute(
        select(Message)
        .options(selectinload(Message.sender))
        .where(Message.room_id == room_id)
        .order_by(desc(Message.created_at))
        .offset(skip)
        .limit(limit)
    )
    msgs = result.scalars().all()
    return list(reversed(msgs))


@router.websocket("/ws/{room_id}")
async def websocket_chat(
    websocket: WebSocket,
    room_id: int,
    token: str | None = Query(default=None),
):
    async with get_session_local()() as db:
        ws_token = get_websocket_token(websocket, token)
        if not ws_token:
            await websocket.close(code=4001)
            return

        user = await get_current_user_ws(ws_token, db)
        if not user:
            await websocket.close(code=4001)
            return

        member = await db.execute(
            select(ChatRoomMember).where(
                ChatRoomMember.room_id == room_id,
                ChatRoomMember.user_id == user.id,
            )
        )
        if not member.scalar_one_or_none():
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

            content = data.get("content", "").strip()
            if not content:
                continue
            if len(content) > 2000:
                await websocket.send_text(json.dumps({"error": "Message too long"}))
                continue

            async with get_session_local()() as db:
                msg = Message(room_id=room_id, sender_id=user.id, content=content)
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
                        body=f"@{user.username}: {content[:80]}",
                        link="/chat",
                    )

                payload = {
                    "id": msg.id,
                    "room_id": msg.room_id,
                    "content": msg.content,
                    "sender": {
                        "id": user.id,
                        "username": user.username,
                        "display_name": user.display_name,
                        "avatar_url": user.avatar_url,
                        "account_type": user.account_type,
                    },
                    "is_read": msg.is_read,
                    "created_at": msg.created_at.isoformat(),
                }
                await db.commit()

            await manager.broadcast(room_id, payload)

    except WebSocketDisconnect:
        manager.disconnect(websocket, room_id)
