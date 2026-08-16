from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.user import AccountType
from app.schemas.common import StrictInput


class UserRegister(StrictInput):
    username: str = Field(min_length=3, max_length=50)
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=72)
    display_name: Optional[str] = Field(default=None, max_length=100)

    @field_validator("username", mode="before")
    @classmethod
    def username_valid(cls, v):
        if not isinstance(v, str):
            return v
        normalized = v.strip().lower()
        if not normalized.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Username can only contain letters, numbers, - and _")
        return normalized

    @field_validator("password")
    @classmethod
    def password_valid(cls, v):
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes")
        return v

    @field_validator("display_name", mode="before")
    @classmethod
    def normalize_display_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class UserLogin(StrictInput):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=72)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        return value.strip().lower()


class UserPublic(BaseModel):
    id: int
    username: str
    display_name: Optional[str]
    bio: Optional[str]
    avatar_url: Optional[str] = None
    account_type: AccountType
    reputation: int
    is_verified: bool
    created_at: datetime
    posts_count: int = 0

    model_config = {"from_attributes": True}


class CurrentUserPublic(UserPublic):
    is_admin: bool = False


class UserUpdate(StrictInput):
    display_name: Optional[str] = Field(default=None, max_length=100)
    bio: Optional[str] = Field(default=None, max_length=500)
    avatar_id: Optional[str] = Field(default=None, max_length=36)

    @field_validator("display_name", "bio", mode="before")
    @classmethod
    def normalize_profile_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("avatar_id", mode="before")
    @classmethod
    def validate_avatar_id(cls, value):
        return str(UUID(str(value))) if value is not None else None


class PasswordConfirmation(StrictInput):
    password: str = Field(min_length=1, max_length=72)

    @field_validator("password")
    @classmethod
    def password_fits_bcrypt(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes")
        return value


class UserProfile(UserPublic):
    is_me: bool = False


class AuthSessionResponse(BaseModel):
    user: CurrentUserPublic
    token_type: str = "cookie"


class SessionStatusResponse(BaseModel):
    authenticated: bool
    user: Optional[CurrentUserPublic] = None
