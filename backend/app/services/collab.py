from __future__ import annotations

from difflib import SequenceMatcher
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.collab import CollabDocumentVersion, CollabSession


def estimate_inserted_chars(previous: str, current: str) -> int:
    inserted = 0
    matcher = SequenceMatcher(a=previous or "", b=current or "")
    for opcode, _a0, _a1, b0, b1 in matcher.get_opcodes():
        if opcode in {"insert", "replace"}:
            inserted += max(0, b1 - b0)
    return inserted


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
    db.add(
        CollabDocumentVersion(
            session_id=session.id,
            title=title,
            content=content,
            source=source,
            summary=summarize_version(source, title, content),
        )
    )
    stale_version_ids = list(
        (
            await db.execute(
                select(CollabDocumentVersion.id)
                .where(CollabDocumentVersion.session_id == session.id)
                .order_by(CollabDocumentVersion.created_at.desc())
                .offset(25)
            )
        )
        .scalars()
        .all()
    )
    if stale_version_ids:
        await db.execute(delete(CollabDocumentVersion).where(CollabDocumentVersion.id.in_(stale_version_ids)))
