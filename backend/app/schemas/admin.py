from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.auth import UserPublic


class ModerationReason(BaseModel):
    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        normalized = " ".join(value.strip().split())
        if len(normalized) < 5:
            raise ValueError("Reason must be at least 5 characters")
        return normalized


class ProfileModerationRequest(ModerationReason):
    reset_username: bool = False
    reset_avatar: bool = False

    @model_validator(mode="after")
    def require_at_least_one_target(self):
        if not self.reset_username and not self.reset_avatar:
            raise ValueError("Choose username or avatar to reset")
        return self


class AdminStats(BaseModel):
    total_users: int
    active_users: int
    inactive_users: int
    admins: int
    published_posts: int
    hidden_posts: int
    visible_comments: int
    hidden_comments: int
    likes: int
    unread_notifications: int
    new_users_24h: int
    moderation_actions: int


class AdminUserOut(UserPublic):
    email: str
    is_active: bool
    is_admin: bool = False


class ModerationActionOut(BaseModel):
    id: int
    admin: UserPublic
    target_user: Optional[UserPublic] = None
    target_type: str
    target_id: int
    action: str
    reason: str
    created_at: datetime

    model_config = {"from_attributes": True}


class AdminDashboard(BaseModel):
    stats: AdminStats
    recent_users: list[AdminUserOut]
    recent_actions: list[ModerationActionOut]
