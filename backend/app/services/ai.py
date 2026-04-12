import asyncio
import json

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.core.logging import get_logger


logger = get_logger(__name__)


async def _extract_error_detail(response: httpx.Response) -> str:
    raw = await response.aread()
    if not raw:
        return ""

    text = raw.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text

    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("detail") or text)
        return str(data.get("message") or text)

    return text


def get_ai_request_headers() -> dict[str, str]:
    if settings.AI_PROVIDER != "zveno":
        raise HTTPException(
            status_code=503,
            detail=f"Unsupported AI provider: {settings.AI_PROVIDER}",
        )
    if not settings.AI_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="ZvenoAI API key is not configured. Add AI_API_KEY to .env",
        )
    if not settings.AI_MODEL or not settings.AI_MODEL.strip():
        raise HTTPException(
            status_code=503,
            detail="ZvenoAI model is not configured. Add AI_MODEL to .env",
        )
    return {
        "Authorization": f"Bearer {settings.AI_API_KEY}",
        "Content-Type": "application/json",
    }


async def stream_ai_text(system_prompt: str, messages: list[dict[str, str]]):
    payload = {
        "model": settings.AI_MODEL.strip(),
        "messages": [{"role": "system", "content": system_prompt}, *messages],
        "stream": True,
        "max_tokens": 2048,
    }
    timeout = httpx.Timeout(connect=20.0, read=120.0, write=20.0, pool=20.0)
    last_error = "ZvenoAI request failed"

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
                        detail = await _extract_error_detail(exc.response)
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
