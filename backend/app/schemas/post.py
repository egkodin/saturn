from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.auth import UserPublic


class PostCreate(BaseModel):
    title: Optional[str] = None
    content: str = Field(min_length=1, max_length=4000)
    image_url: Optional[str] = Field(default=None, max_length=512)
    ai_assisted: bool = False
    human_contribution: Optional[int] = Field(default=None, ge=0, le=100)
    ai_contribution: Optional[int] = Field(default=None, ge=0, le=100)
    ai_model: Optional[str] = None


class PostUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = Field(default=None, min_length=1, max_length=4000)
    image_url: Optional[str] = Field(default=None, max_length=512)


class CommentCreate(BaseModel):
    content: str = Field(min_length=1, max_length=1000)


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
    likes: int
    liked_by_me: bool = False
    comments_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PostDetail(PostOut):
    comments: list[CommentOut] = Field(default_factory=list)
