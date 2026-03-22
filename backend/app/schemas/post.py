from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime
from app.schemas.auth import UserPublic


class PostCreate(BaseModel):
    title: Optional[str] = None
    content: str
    ai_assisted: bool = False
    human_contribution: Optional[int] = Field(default=None, ge=0, le=100)
    ai_contribution: Optional[int] = Field(default=None, ge=0, le=100)
    ai_model: Optional[str] = None


class PostUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None


class CommentCreate(BaseModel):
    content: str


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
    author: UserPublic
    ai_assisted: bool
    human_contribution: Optional[int]
    ai_contribution: Optional[int]
    ai_model: Optional[str]
    likes: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PostDetail(PostOut):
    comments: list[CommentOut] = Field(default_factory=list)
