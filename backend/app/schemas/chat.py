from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.auth import UserPublic


# ── Chat ────────────────────────────────────────────────────────────────────

class RoomCreate(BaseModel):
    name: Optional[str] = None
    member_usernames: list[str] = Field(default_factory=list)

    @field_validator("member_usernames")
    @classmethod
    def normalize_member_usernames(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for item in value:
            username = item.strip().lstrip("@").lower()
            if username:
                normalized.append(username)
        return list(dict.fromkeys(normalized))


class RoomMembersAdd(BaseModel):
    usernames: list[str] = Field(default_factory=list, min_length=1)

    @field_validator("usernames")
    @classmethod
    def normalize_usernames(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for item in value:
            username = item.strip().lstrip("@").lower()
            if username:
                normalized.append(username)
        return list(dict.fromkeys(normalized))


class RoomUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class MessageOut(BaseModel):
    id: int
    room_id: int
    content: str
    image_url: Optional[str] = None
    deleted_for_all: bool = False
    sender: UserPublic
    is_read: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class RoomOut(BaseModel):
    id: int
    name: Optional[str]
    is_direct: bool
    created_at: datetime
    member_count: int = 0
    member_usernames: list[str] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class CollabCreate(BaseModel):
    title: Optional[str] = "Untitled"


class CollabUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None


class CollabPrompt(BaseModel):
    prompt: str = Field(min_length=1, max_length=1500)
    current_content: str = Field(default="", max_length=20000)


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


class CollabVersionOut(BaseModel):
    id: int
    title: Optional[str]
    content: str
    source: str
    summary: Optional[str]
    created_at: datetime

    model_config = {"from_attributes": True}
