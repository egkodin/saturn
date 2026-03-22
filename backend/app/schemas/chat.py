from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime
from app.schemas.auth import UserPublic


# ── Chat ────────────────────────────────────────────────────────────────────

class RoomCreate(BaseModel):
    name: Optional[str] = None
    member_ids: list[int] = Field(default_factory=list)


class MessageOut(BaseModel):
    id: int
    room_id: int
    content: str
    sender: UserPublic
    is_read: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class RoomOut(BaseModel):
    id: int
    name: Optional[str]
    is_direct: bool
    created_at: datetime

    model_config = {"from_attributes": True}


# ── Collab ───────────────────────────────────────────────────────────────────

class CollabCreate(BaseModel):
    title: Optional[str] = "Untitled"


class CollabUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None


class CollabPrompt(BaseModel):
    prompt: str
    current_content: str = ""


class CollabMessageOut(BaseModel):
    id: int
    role: str
    content: str
    created_at: datetime

    model_config = {"from_attributes": True}


class CollabSessionOut(BaseModel):
    id: int
    title: Optional[str]
    content: str
    owner_id: int
    human_chars: int
    ai_chars: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
