from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification, NotificationType


async def create_notification(
    db: AsyncSession,
    *,
    user_id: int,
    type: NotificationType,
    title: str,
    body: str,
    link: str | None = None,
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
