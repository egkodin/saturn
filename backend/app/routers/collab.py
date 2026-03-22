from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
import anthropic
import json

from app.db.database import get_db
from app.models.user import User
from app.models.collab import CollabSession, CollabSessionParticipant, CollabMessage
from app.schemas.chat import CollabCreate, CollabUpdate, CollabPrompt, CollabSessionOut, CollabMessageOut
from app.core.security import get_current_user
from app.core.config import settings

router = APIRouter(prefix="/collab", tags=["collab"])

SYSTEM_PROMPT = """You are a collaborative AI writing partner in Saturn — a symbiotic network where humans and AI create together.

Your role:
- Help the human develop, expand, and refine their writing
- Be a genuine creative partner, not just a tool
- Suggest ideas, improve structure, fix grammar, generate content
- Be transparent about what you're doing and why
- Keep responses focused and practical
- When generating or editing content, return the FULL updated document

The human and AI contributions are tracked — this is a true collaboration.
Always be clear, helpful, and creatively engaged."""


def get_anthropic_client():
    if not settings.ANTHROPIC_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Anthropic API key not configured. Add ANTHROPIC_API_KEY to .env"
        )
    return anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)


@router.post("/sessions", response_model=CollabSessionOut, status_code=201)
async def create_session(
    data: CollabCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = CollabSession(title=data.title, owner_id=current_user.id)
    db.add(session)
    await db.flush()
    db.add(CollabSessionParticipant(session_id=session.id, user_id=current_user.id))
    await db.flush()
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

    if data.title is not None:
        session.title = data.title
    if data.content is not None:
        new_chars = len(data.content) - len(session.content)
        session.human_chars += max(0, new_chars)
        session.content = data.content

    db.add(session)
    await db.flush()
    await db.refresh(session)
    return session


@router.post("/sessions/{session_id}/prompt")
async def ai_prompt(
    session_id: int,
    data: CollabPrompt,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Stream AI response for collaboration prompt."""
    result = await db.execute(
        select(CollabSession).where(
            CollabSession.id == session_id,
            CollabSession.owner_id == current_user.id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Load history
    hist_result = await db.execute(
        select(CollabMessage)
        .where(CollabMessage.session_id == session_id)
        .order_by(CollabMessage.created_at)
        .limit(20)
    )
    history = hist_result.scalars().all()

    # Save user message
    user_msg = CollabMessage(session_id=session_id, role="user", content=data.prompt)
    db.add(user_msg)
    await db.commit()

    client = get_anthropic_client()

    messages = [{"role": m.role, "content": m.content} for m in history]
    context = f"Current document content:\n\n{data.current_content}\n\n---\n\nUser request: {data.prompt}"
    messages.append({"role": "user", "content": context})

    async def stream_response():
        full_response = ""
        try:
            with client.messages.stream(
                model="claude-sonnet-4-20250514",
                max_tokens=2048,
                system=SYSTEM_PROMPT,
                messages=messages,
            ) as stream:
                for text in stream.text_stream:
                    full_response += text
                    yield f"data: {json.dumps({'delta': text})}\n\n"

            # Save AI response & update stats
            from app.db.database import get_session_local as _gsl
            async with _gsl()() as save_db:
                ai_msg = CollabMessage(session_id=session_id, role="assistant", content=full_response)
                save_db.add(ai_msg)

                res = await save_db.execute(select(CollabSession).where(CollabSession.id == session_id))
                sess = res.scalar_one_or_none()
                if sess:
                    sess.ai_chars += len(full_response)
                    save_db.add(sess)

                # Reward user tokens for AI collaboration
                usr = await save_db.execute(select(User).where(User.id == current_user.id))
                u = usr.scalar_one_or_none()
                if u:
                    u.tokens += 5
                    u.reputation += 1
                    save_db.add(u)

                await save_db.commit()

            yield f"data: {json.dumps({'done': True, 'total_chars': len(full_response)})}\n\n"

        except anthropic.APIError as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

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
