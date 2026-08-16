from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.core.logging import get_logger


logger = get_logger(__name__)
_client: httpx.AsyncClient | None = None
_RETRYABLE_STATUS_CODES = {408, 409, 429, 500, 502, 503, 504}


@dataclass(frozen=True)
class AIStreamEvent:
    type: str
    delta: str = ""
    finish_reason: str | None = None


def get_ai_request_headers() -> dict[str, str]:
    if settings.AI_PROVIDER != "zveno" or not settings.AI_API_KEY or not settings.AI_MODEL.strip():
        raise HTTPException(status_code=503, detail="AI service is not configured")
    return {
        "Authorization": f"Bearer {settings.AI_API_KEY}",
        "Content-Type": "application/json",
    }


def get_ai_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=20.0, read=120.0, write=20.0, pool=20.0)
        )
    return _client


async def close_ai_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
    _client = None


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        retry_after = getattr(response, "headers", {}).get("Retry-After")
        if retry_after:
            try:
                return min(max(float(retry_after), 0.0), 10.0)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    return min(max((retry_at - datetime.now(timezone.utc)).total_seconds(), 0.0), 10.0)
                except (TypeError, ValueError, OverflowError):
                    pass
    return float(2 ** (attempt - 1))


async def _retry_provider_response(response: httpx.Response, attempt: int) -> bool:
    if response.status_code < 400:
        return False
    if response.status_code not in _RETRYABLE_STATUS_CODES:
        raise HTTPException(status_code=503, detail="AI provider rejected the request")
    if attempt >= 2:
        raise RuntimeError("AI provider request failed")
    await response.aread()
    await asyncio.sleep(_retry_delay(response, attempt))
    return True


def _event_choice(raw_event: str) -> dict | None:
    try:
        event = json.loads(raw_event)
        choice = event.get("choices", [{}])[0]
    except (json.JSONDecodeError, IndexError, TypeError, AttributeError):
        return None
    return choice if isinstance(choice, dict) else None


async def _provider_events(response: httpx.Response):
    finish_reason: str | None = None
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        raw_event = line[5:].strip()
        if raw_event == "[DONE]":
            yield AIStreamEvent(type="done", finish_reason=finish_reason)
            return
        choice = _event_choice(raw_event)
        if choice is None:
            continue
        if choice.get("finish_reason") is not None:
            finish_reason = str(choice["finish_reason"])
        delta_payload = choice.get("delta")
        delta = delta_payload.get("content") if isinstance(delta_payload, dict) else None
        if isinstance(delta, str) and delta:
            yield AIStreamEvent(type="delta", delta=delta)
    raise RuntimeError("AI provider stream ended unexpectedly")


async def stream_ai_text(system_prompt: str, messages: list[dict[str, str]]):
    payload = {
        "model": settings.AI_MODEL.strip(),
        "messages": [{"role": "system", "content": system_prompt}, *messages],
        "stream": True,
        "max_tokens": settings.AI_MAX_OUTPUT_TOKENS,
    }
    client = get_ai_client()
    for attempt in range(1, 3):
        emitted_delta = False
        response_for_retry: httpx.Response | None = None
        try:
            async with client.stream(
                "POST",
                settings.AI_BASE_URL,
                headers=get_ai_request_headers(),
                json=payload,
            ) as response:
                response_for_retry = response
                if await _retry_provider_response(response, attempt):
                    continue
                async for event in _provider_events(response):
                    if event.type == "delta":
                        emitted_delta = True
                    yield event
                return
        except HTTPException:
            raise
        except (httpx.HTTPError, RuntimeError) as exc:
            logger.warning("AI provider request failed attempt=%s", attempt)
            if emitted_delta or attempt >= 2:
                raise RuntimeError("AI service temporarily unavailable") from exc
            await asyncio.sleep(_retry_delay(response_for_retry, attempt))


async def complete_ai_text(
    system_prompt: str,
    messages: list[dict[str, str]],
    *,
    max_chars: int = 20_000,
) -> str:
    output = ""
    finish_reason: str | None = None
    saw_done = False
    async for event in stream_ai_text(system_prompt, messages):
        if event.type == "delta":
            if len(output) + len(event.delta) > max_chars:
                raise RuntimeError("AI output exceeds the allowed size")
            output += event.delta
        elif event.type == "done":
            saw_done = True
            finish_reason = event.finish_reason
    if not saw_done or finish_reason != "stop" or not output.strip():
        raise RuntimeError("AI provider returned incomplete output")
    return output.strip()
