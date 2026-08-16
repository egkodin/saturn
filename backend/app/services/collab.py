from __future__ import annotations

from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.collab import CollabDocumentVersion, CollabSession


def estimate_inserted_chars(previous: str, current: str) -> int:
    previous = previous or ""
    current = current or ""
    prefix = 0
    max_prefix = min(len(previous), len(current))
    while prefix < max_prefix and previous[prefix] == current[prefix]:
        prefix += 1
    suffix = 0
    max_suffix = min(len(previous) - prefix, len(current) - prefix)
    while suffix < max_suffix and previous[-(suffix + 1)] == current[-(suffix + 1)]:
        suffix += 1
    return max(len(current) - prefix - suffix, 0)


def summarize_version(source: str, title: Optional[str], content: str) -> str:
    title_part = (title or "Без названия").strip()
    preview = " ".join((content or "").split())[:72].strip()
    if not preview:
        preview = "Пустой документ"
    return f"{source.title()}: {title_part} · {preview}"


async def save_session_version(
    db: AsyncSession,
    session: CollabSession,
    *,
    source: str,
    title: Optional[str],
    content: str,
) -> None:
    version = CollabDocumentVersion(
        session_id=session.id,
        title=title,
        content=content,
        source=source,
        summary=summarize_version(source, title, content),
    )
    db.add(version)
    await db.flush()
    stale_version_ids = list(
        (
            await db.execute(
                select(CollabDocumentVersion.id)
                .where(CollabDocumentVersion.session_id == session.id)
                .order_by(
                    CollabDocumentVersion.created_at.desc(),
                    CollabDocumentVersion.id.desc(),
                )
                .offset(25)
            )
        )
        .scalars()
        .all()
    )
    if stale_version_ids:
        await db.execute(delete(CollabDocumentVersion).where(CollabDocumentVersion.id.in_(stale_version_ids)))
