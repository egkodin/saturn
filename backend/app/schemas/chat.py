from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.auth import UserPublic
from app.schemas.common import StrictInput


# ── Chat ────────────────────────────────────────────────────────────────────

class RoomCreate(StrictInput):
    name: Optional[str] = Field(default=None, max_length=200)
    member_usernames: list[str] = Field(default_factory=list, max_length=99)

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("member_usernames", mode="before")
    @classmethod
    def normalize_member_usernames(cls, value):
        if not isinstance(value, list):
            return value
        if len(value) > 99:
            raise ValueError("A room can include at most 99 invited users")
        normalized: list[str] = []
        for item in value:
            if not isinstance(item, str):
                return value
            username = item.strip().lstrip("@").lower()
            if len(username) > 50:
                raise ValueError("Username must be at most 50 characters")
            if username:
                normalized.append(username)
        return list(dict.fromkeys(normalized))


class RoomMembersAdd(StrictInput):
    usernames: list[str] = Field(default_factory=list, min_length=1, max_length=100)

    @field_validator("usernames", mode="before")
    @classmethod
    def normalize_usernames(cls, value):
        if not isinstance(value, list):
            return value
        if len(value) > 100:
            raise ValueError("At most 100 usernames can be submitted")
        normalized: list[str] = []
        for item in value:
            if not isinstance(item, str):
                return value
            username = item.strip().lstrip("@").lower()
            if len(username) > 50:
                raise ValueError("Username must be at most 50 characters")
            if username:
                normalized.append(username)
        return list(dict.fromkeys(normalized))


class RoomUpdate(StrictInput):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class MessageOut(BaseModel):
    id: int
    room_id: int
    client_id: Optional[str] = None
    content: str
    image_url: Optional[str] = None
    deleted_for_all: bool = False
    sender: UserPublic
    created_at: datetime

    model_config = {"from_attributes": True}


class WebSocketMessageCreate(StrictInput):
    type: Literal["message.create"]
    client_id: UUID
    content: str = Field(default="", max_length=2000)
    image_id: Optional[UUID] = None

    @field_validator("content", mode="before")
    @classmethod
    def normalize_content(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def require_content_or_image(self):
        if not self.content and self.image_id is None:
            raise ValueError("Message content or image is required")
        return self


class RoomOut(BaseModel):
    id: int
    name: Optional[str]
    is_direct: bool
    created_at: datetime
    member_count: int = 0
    member_usernames: list[str] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class CollabCreate(StrictInput):
    title: Optional[str] = Field(default="Untitled", max_length=300)

    @field_validator("title", mode="before")
    @classmethod
    def normalize_title(cls, value):
        return value.strip() if isinstance(value, str) else value


class CollabUpdate(StrictInput):
    title: Optional[str] = Field(default=None, max_length=300)
    content: Optional[str] = Field(default=None, max_length=20000)
    base_revision: int = Field(ge=0)

    @field_validator("title", mode="before")
    @classmethod
    def normalize_update_title(cls, value):
        return value.strip() if isinstance(value, str) else value


class CollabPrompt(StrictInput):
    prompt: str = Field(min_length=1, max_length=1500)
    base_revision: int = Field(ge=0)
    mode: Literal["rewrite", "discuss"] = "rewrite"

    @field_validator("prompt", mode="before")
    @classmethod
    def normalize_prompt(cls, value):
        return value.strip() if isinstance(value, str) else value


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
    revision: int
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


class ProjectAgentPrompt(StrictInput):
    prompt: str = Field(min_length=1, max_length=1500)

    @field_validator("prompt", mode="before")
    @classmethod
    def normalize_agent_prompt(cls, value):
        return value.strip() if isinstance(value, str) else value


class ProjectSummaryDraft(StrictInput):
    decisions: list[str] = Field(default_factory=list, max_length=20)
    completed: list[str] = Field(default_factory=list, max_length=20)
    open_tasks: list[str] = Field(default_factory=list, max_length=20)
    ownership: list[str] = Field(default_factory=list, max_length=20)
    next_steps: list[str] = Field(default_factory=list, max_length=20)


class ProjectSummaryOut(ProjectSummaryDraft):
    id: int
    room_id: int
    created_at: datetime


class ProjectTaskDraft(StrictInput):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    priority: Literal["low", "medium", "high"] = "medium"
    assignee_username: Optional[str] = Field(default=None, max_length=50)

    @field_validator("title", "assignee_username", mode="before")
    @classmethod
    def normalize_task_text(cls, value):
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @field_validator("description", mode="before")
    @classmethod
    def normalize_task_description(cls, value):
        return value.strip() if isinstance(value, str) else value


class ProjectTaskSuggestions(StrictInput):
    tasks: list[ProjectTaskDraft] = Field(default_factory=list, max_length=20)


class ProjectTasksCreate(StrictInput):
    tasks: list[ProjectTaskDraft] = Field(min_length=1, max_length=20)


class ProjectTaskUpdate(StrictInput):
    status: Literal["open", "done"]


class ProjectTaskOut(BaseModel):
    id: int
    room_id: int
    title: str
    description: str
    priority: str
    status: str
    assignee_username: Optional[str]
    created_at: datetime
    updated_at: datetime


class ProjectAgentReplyOut(BaseModel):
    id: int
    room_id: int
    prompt: str
    content: str
    created_at: datetime


class ProjectContextOut(BaseModel):
    latest_summary: Optional[ProjectSummaryOut] = None
    tasks: list[ProjectTaskOut] = Field(default_factory=list)
    agent_history: list[ProjectAgentReplyOut] = Field(default_factory=list)
