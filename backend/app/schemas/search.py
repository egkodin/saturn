from pydantic import BaseModel, Field

from app.schemas.auth import UserPublic
from app.schemas.post import PostOut


class SearchResponse(BaseModel):
    query: str = Field(min_length=1)
    users: list[UserPublic]
    posts: list[PostOut]
