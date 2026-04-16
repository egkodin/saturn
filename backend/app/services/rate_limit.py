from __future__ import annotations

from fastapi import HTTPException, Request, Response

from app.core.logging import get_logger
from app.services.security_state import RateLimitOutcome, SecurityStateUnavailable


logger = get_logger("app.security")


def get_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def apply_rate_limit_headers(response: Response, outcome: RateLimitOutcome) -> None:
    response.headers["X-RateLimit-Limit"] = str(outcome.limit)
    response.headers["X-RateLimit-Remaining"] = str(outcome.remaining)
    response.headers["X-RateLimit-Reset"] = str(outcome.reset_at)


async def enforce_rate_limit(
    request: Request,
    *,
    scope: str,
    key: str,
    limit: int,
    window_seconds: int,
    fail_closed: bool,
) -> RateLimitOutcome:
    try:
        outcome = await request.app.state.security_state.consume_rate_limit(
            scope=scope,
            key=key,
            limit=limit,
            window_seconds=window_seconds,
        )
    except SecurityStateUnavailable as exc:
        logger.warning("Security limiter unavailable for scope=%s key=%s", scope, key)
        if fail_closed:
            raise HTTPException(status_code=503, detail="Security service temporarily unavailable") from exc
        return RateLimitOutcome(
            allowed=True,
            limit=limit,
            remaining=limit,
            retry_after=0,
            reset_at=0,
        )

    if not outcome.allowed:
        logger.warning("Rate limit hit for scope=%s key=%s retry_after=%s", scope, key, outcome.retry_after)
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(outcome.retry_after)},
        )
    return outcome
