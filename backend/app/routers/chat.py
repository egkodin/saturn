from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from sqlalchemy.orm import selectinload
from typing import Dict, Set
import json

from app.db.database import get_db, get_session_local
from app.models.user import User
from app.models.message import ChatRoom, ChatRoomMember, Message
from app.schemas.chat import RoomCreate, RoomOut, MessageOut
from app.core.security import get_current_user, get_current_user_ws

router = APIRouter(prefix="/chat", tags=["chat"])


# ── WebSocket connection manager ──────────────────────────────────────────────

class ConnectionManager:
    def __init__(self):
        # room_id -> set of websockets
        self.rooms: Dict[int, Set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, room_id: int):
        await websocket.accept()
        self.rooms.setdefault(room_id, set()).add(websocket)

    def disconnect(self, websocket: WebSocket, room_id: int):
        if room_id in self.rooms:
            self.rooms[room_id].discard(websocket)

    async def broadcast(self, room_id: int, message: dict, exclude: WebSocket = None):
        dead = set()
        for ws in self.rooms.get(room_id, set()):
            if ws == exclude:
                continue
            try:
                await ws.send_text(json.dumps(message))
            except Exception:
                dead.add(ws)
        for ws in dead:
            self.rooms[room_id].discard(ws)


manager = ConnectionManager()


# ── REST endpoints ────────────────────────────────────────────────────────────

@router.post("/rooms", response_model=RoomOut, status_code=201)
async def create_room(
    data: RoomCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_direct = len(data.member_ids) == 1
    room = ChatRoom(name=data.name, is_direct=is_direct)
    db.add(room)
    await db.flush()

    # Add creator
    db.add(ChatRoomMember(room_id=room.id, user_id=current_user.id))
    # Add other members
    for uid in data.member_ids:
        if uid != current_user.id:
            db.add(ChatRoomMember(room_id=room.id, user_id=uid))

    await db.flush()
    await db.refresh(room)
    return room


@router.get("/rooms", response_model=list[RoomOut])
async def get_my_rooms(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(ChatRoom)
        .join(ChatRoomMember, ChatRoom.id == ChatRoomMember.room_id)
        .where(ChatRoomMember.user_id == current_user.id)
        .order_by(desc(ChatRoom.created_at))
    )
    return result.scalars().all()


@router.get("/rooms/{room_id}/messages", response_model=list[MessageOut])
async def get_messages(
    room_id: int,
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Verify membership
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


# ── WebSocket endpoint ────────────────────────────────────────────────────────

@router.websocket("/ws/{room_id}")
async def websocket_chat(
    websocket: WebSocket,
    room_id: int,
    token: str = Query(...),
):
    async with get_session_local()() as db:
        user = await get_current_user_ws(token, db)
        if not user:
            await websocket.close(code=4001)
            return

        # Verify room membership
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
            data = json.loads(raw)
            content = data.get("content", "").strip()
            if not content:
                continue

            # Persist to DB
            async with get_session_local()() as db:
                msg = Message(room_id=room_id, sender_id=user.id, content=content)
                db.add(msg)
                await db.flush()
                await db.refresh(msg, ["sender"])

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
                    "created_at": msg.created_at.isoformat(),
                }

            # Broadcast to room
            await manager.broadcast(room_id, payload)

    except WebSocketDisconnect:
        manager.disconnect(websocket, room_id)
