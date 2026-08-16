from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.auth import UserPublic
from app.schemas.common import StrictInput


class PostCreate(StrictInput):
    title: Optional[str] = Field(default=None, max_length=300)
    content: str = Field(min_length=1, max_length=4000)
    image_id: Optional[str] = Field(default=None, max_length=36)
    ai_assisted: bool = False
    human_contribution: Optional[int] = Field(default=None, ge=0, le=100)
    ai_contribution: Optional[int] = Field(default=None, ge=0, le=100)
    ai_model: Optional[str] = Field(default=None, max_length=100)

    @field_validator("title", "content", mode="before")
    @classmethod
    def normalize_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("image_id", mode="before")
    @classmethod
    def validate_image_id(cls, value):
        return str(UUID(str(value))) if value is not None else None

    @model_validator(mode="after")
    def validate_contributions(self):
        if (self.human_contribution is None) != (self.ai_contribution is None):
            raise ValueError("Both contribution percentages are required together")
        if self.human_contribution is not None and self.human_contribution + self.ai_contribution != 100:
            raise ValueError("Contribution percentages must total 100")
        return self


class PostUpdate(StrictInput):
    title: Optional[str] = Field(default=None, max_length=300)
    content: Optional[str] = Field(default=None, min_length=1, max_length=4000)
    image_id: Optional[str] = Field(default=None, max_length=36)

    @field_validator("title", "content", mode="before")
    @classmethod
    def normalize_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("image_id", mode="before")
    @classmethod
    def validate_image_id(cls, value):
        return str(UUID(str(value))) if value is not None else None


class CommentCreate(StrictInput):
    content: str = Field(min_length=1, max_length=1000)

    @field_validator("content", mode="before")
    @classmethod
    def normalize_content(cls, value):
        return value.strip() if isinstance(value, str) else value


class CommentOut(BaseModel):
    id: int
    content: str
    author: UserPublic
    created_at: datetime

    model_config = {"from_attributes": True}


class PostOut(BaseModel):
    id: int
    title: Optional[str]
    content: str
    image_url: Optional[str] = None
    author: UserPublic
    ai_assisted: bool
    human_contribution: Optional[int]
    ai_contribution: Optional[int]
    ai_model: Optional[str]
    likes: int = 0
    liked_by_me: bool = False
    comments_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PostDetail(PostOut):
    pass
