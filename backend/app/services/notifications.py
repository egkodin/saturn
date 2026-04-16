from __future__ import annotations

from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification, NotificationType


async def create_notification(
    db: AsyncSession,
    *,
    user_id: int,
    type: NotificationType,
    title: str,
    body: str,
    link: Optional[str] = None,
) -> None:
    db.add(
        Notification(
            user_id=user_id,
            type=type,
            title=title,
            body=body,
            link=link,
        )
    )
