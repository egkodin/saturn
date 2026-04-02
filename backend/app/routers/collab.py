import asyncio
import json

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import get_current_user
from app.db.database import get_db, get_session_local
from app.models.collab import (
    CollabDocumentVersion,
    CollabMessage,
    CollabSession,
    CollabSessionParticipant,
)
from app.models.user import User
from app.schemas.chat import (
    CollabCreate,
    CollabMessageOut,
    CollabPrompt,
    CollabSessionOut,
    CollabUpdate,
    CollabVersionOut,
)
from app.services.collab import estimate_inserted_chars, save_session_version

router = APIRouter(prefix="/collab", tags=["collab"])
logger = get_logger(__name__)

SYSTEM_PROMPT = """You are a collaborative AI writing partner in Saturn.

Your role:
- Help the human develop, expand, and refine their writing
- Be a genuine creative partner, not just a tool
- Suggest ideas, improve structure, fix grammar, generate content
- Be transparent about what you're doing and why
- Keep responses focused and practical
- When generating or editing content, return the FULL updated document

The human and AI contributions are tracked.
Always be clear, helpful, and creatively engaged."""


def get_ai_request_headers() -> dict[str, str]:
    if settings.AI_PROVIDER != "openrouter":
        raise HTTPException(
            status_code=503,
            detail=f"Unsupported AI provider: {settings.AI_PROVIDER}",
        )
    if not settings.AI_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="AI provider key not configured. Add AI_API_KEY to .env",
        )
    return {
        "Authorization": f"Bearer {settings.AI_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": settings.AI_SITE_URL,
        "X-Title": settings.AI_APP_NAME,
    }


async def stream_openrouter_text(messages: list[dict[str, str]]):
    payload = {
        "model": settings.AI_MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *messages],
        "stream": True,
        "max_tokens": 2048,
    }
    timeout = httpx.Timeout(connect=20.0, read=120.0, write=20.0, pool=20.0)
    last_error = "AI provider request failed"

    for attempt in range(1, 4):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    settings.AI_BASE_URL,
                    headers=get_ai_request_headers(),
                    json=payload,
                ) as response:
                    try:
                        response.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        detail = exc.response.text
                        try:
                            data = exc.response.json()
                            detail = data.get("error", {}).get("message") or data.get("message") or detail
                        except ValueError:
                            pass
                        last_error = detail or last_error
                        retryable = exc.response.status_code in {408, 409, 429, 500, 502, 503, 504}
                        if retryable and attempt < 3:
                            await asyncio.sleep(2 ** (attempt - 1))
                            continue
                        raise RuntimeError(last_error) from exc

                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        raw_event = line[6:].strip()
                        if raw_event == "[DONE]":
                            return
                        try:
                            event = json.loads(raw_event)
                        except json.JSONDecodeError:
                            continue
                        delta = event.get("choices", [{}])[0].get("delta", {}).get("content")
                        if delta:
                            yield delta
                    return
        except httpx.HTTPError as exc:
            last_error = str(exc)
            logger.warning("AI request attempt %s failed: %s", attempt, exc)
            if attempt == 3:
                raise RuntimeError(last_error) from exc
            await asyncio.sleep(2 ** (attempt - 1))


@router.post("/sessions", response_model=CollabSessionOut, status_code=201)
async def create_session(
    data: CollabCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = CollabSession(title=(data.title or "Untitled").strip(), owner_id=current_user.id)
    db.add(session)
    await db.flush()
    db.add(CollabSessionParticipant(session_id=session.id, user_id=current_user.id))
    await db.flush()
    await save_session_version(db, session, source="manual", title=session.title, content=session.content)
    await db.refresh(session)
    return session


@router.get("/sessions", response_model=list[CollabSessionOut])
async def get_my_sessions(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(CollabSession)
        .where(CollabSession.owner_id == current_user.id)
        .order_by(CollabSession.updated_at.desc())
    )
    return result.scalars().all()


@router.get("/sessions/{session_id}", response_model=CollabSessionOut)
async def get_session(
    session_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.get("/sessions/{session_id}/history", response_model=list[CollabMessageOut])
async def get_session_history(
    session_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session_result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    if not session_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Session not found")

    result = await db.execute(
        select(CollabMessage)
        .where(CollabMessage.session_id == session_id)
        .order_by(CollabMessage.created_at)
    )
    return result.scalars().all()


@router.get("/sessions/{session_id}/versions", response_model=list[CollabVersionOut])
async def get_session_versions(
    session_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session_result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    if not session_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Session not found")

    versions = await db.execute(
        select(CollabDocumentVersion)
        .where(CollabDocumentVersion.session_id == session_id)
        .order_by(CollabDocumentVersion.created_at.desc())
    )
    return versions.scalars().all()


@router.patch("/sessions/{session_id}", response_model=CollabSessionOut)
async def update_session_content(
    session_id: int,
    data: CollabUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    changed = False
    new_title = session.title
    new_content = session.content
    if data.title is not None:
        new_title = data.title.strip() or "Untitled"
        changed = changed or new_title != session.title
    if data.content is not None:
        new_content = data.content
        changed = changed or new_content != session.content

    if not changed:
        return session

    if data.content is not None:
        session.human_chars += estimate_inserted_chars(session.content, new_content)
        session.content = new_content
    session.title = new_title
    db.add(session)
    await db.flush()
    await save_session_version(db, session, source="manual", title=session.title, content=session.content)
    await db.refresh(session)
    return session


@router.post("/sessions/{session_id}/rollback/{version_id}", response_model=CollabSessionOut)
async def rollback_session(
    session_id: int,
    version_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session_result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    session = session_result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    version_result = await db.execute(
        select(CollabDocumentVersion).where(
            CollabDocumentVersion.id == version_id,
            CollabDocumentVersion.session_id == session_id,
        )
    )
    version = version_result.scalar_one_or_none()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")

    session.title = version.title or "Untitled"
    session.content = version.content
    session.human_chars += estimate_inserted_chars("", version.content)
    db.add(session)
    await db.flush()
    await save_session_version(db, session, source="rollback", title=session.title, content=session.content)
    await db.refresh(session)
    return session


@router.post("/sessions/{session_id}/prompt")
async def ai_prompt(
    session_id: int,
    data: CollabPrompt,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    hist_result = await db.execute(
        select(CollabMessage)
        .where(CollabMessage.session_id == session_id)
        .order_by(CollabMessage.created_at.desc())
        .limit(20)
    )
    history = list(reversed(hist_result.scalars().all()))

    user_msg = CollabMessage(session_id=session_id, role="user", content=data.prompt)
    db.add(user_msg)
    await db.commit()

    messages = [{"role": m.role, "content": m.content} for m in history]
    context = f"Current document content:\n\n{data.current_content}\n\n---\n\nUser request: {data.prompt}"
    messages.append({"role": "user", "content": context})

    async def stream_response():
        full_response = ""
        try:
            async for text_delta in stream_openrouter_text(messages):
                full_response += text_delta
                yield f"data: {json.dumps({'delta': text_delta})}\n\n"

            async with get_session_local()() as save_db:
                ai_msg = CollabMessage(session_id=session_id, role="assistant", content=full_response)
                save_db.add(ai_msg)

                res = await save_db.execute(select(CollabSession).where(CollabSession.id == session_id))
                sess = res.scalar_one_or_none()
                if sess:
                    sess.ai_chars += estimate_inserted_chars(sess.content, full_response)
                    sess.content = full_response
                    save_db.add(sess)
                    await save_session_version(
                        save_db,
                        sess,
                        source="ai",
                        title=sess.title,
                        content=sess.content,
                    )

                usr = await save_db.execute(select(User).where(User.id == current_user.id))
                user_obj = usr.scalar_one_or_none()
                if user_obj:
                    user_obj.tokens += 5
                    user_obj.reputation += 1
                    save_db.add(user_obj)

                await save_db.commit()

            yield f"data: {json.dumps({'done': True, 'total_chars': len(full_response)})}\n\n"
        except (HTTPException, httpx.HTTPError, RuntimeError) as exc:
            logger.warning("AI stream failed for session %s: %s", session_id, exc)
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    return StreamingResponse(
        stream_response(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(
    session_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    await db.delete(session)
