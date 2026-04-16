from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

import redis.asyncio as redis

from app.core.config import settings


class SecurityStateUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class RateLimitOutcome:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int
    reset_at: int


class SecurityState(Protocol):
    async def close(self) -> None: ...

    async def ping(self) -> bool: ...

    async def revoke_access_token(self, jti: str, ttl_seconds: int) -> None: ...

    async def is_access_token_revoked(self, jti: str) -> bool: ...

    async def revoke_refresh_token(self, jti: str, ttl_seconds: int) -> None: ...

    async def is_refresh_token_revoked(self, jti: str) -> bool: ...

    async def set_refresh_family_current(self, family_id: str, refresh_jti: str, ttl_seconds: int) -> None: ...

    async def get_refresh_family_current(self, family_id: str) -> str | None: ...

    async def revoke_refresh_family(self, family_id: str, ttl_seconds: int) -> None: ...

    async def is_refresh_family_revoked(self, family_id: str) -> bool: ...

    async def consume_rate_limit(
        self,
        scope: str,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitOutcome: ...


class RedisSecurityState:
    def __init__(self, redis_url: str):
        self._client = redis.from_url(redis_url, decode_responses=True)

    async def close(self) -> None:
        await self._client.aclose()

    async def ping(self) -> bool:
        try:
            return bool(await self._client.ping())
        except redis.RedisError as exc:
            raise SecurityStateUnavailable("Security state store is unavailable") from exc

    async def revoke_access_token(self, jti: str, ttl_seconds: int) -> None:
        await self._setex_if_ttl(self._access_key(jti), ttl_seconds, "1")

    async def is_access_token_revoked(self, jti: str) -> bool:
        return await self._exists(self._access_key(jti))

    async def revoke_refresh_token(self, jti: str, ttl_seconds: int) -> None:
        await self._setex_if_ttl(self._refresh_key(jti), ttl_seconds, "1")

    async def is_refresh_token_revoked(self, jti: str) -> bool:
        return await self._exists(self._refresh_key(jti))

    async def set_refresh_family_current(self, family_id: str, refresh_jti: str, ttl_seconds: int) -> None:
        await self._setex_if_ttl(self._family_current_key(family_id), ttl_seconds, refresh_jti)

    async def get_refresh_family_current(self, family_id: str) -> str | None:
        try:
            return await self._client.get(self._family_current_key(family_id))
        except redis.RedisError as exc:
            raise SecurityStateUnavailable("Security state store is unavailable") from exc

    async def revoke_refresh_family(self, family_id: str, ttl_seconds: int) -> None:
        await self._setex_if_ttl(self._family_revoked_key(family_id), ttl_seconds, "1")

    async def is_refresh_family_revoked(self, family_id: str) -> bool:
        return await self._exists(self._family_revoked_key(family_id))

    async def consume_rate_limit(
        self,
        scope: str,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitOutcome:
        if limit <= 0 or window_seconds <= 0:
            raise ValueError("Rate limit requires positive limit and window")

        now = int(time.time())
        window_start = now - (now % window_seconds)
        reset_at = window_start + window_seconds
        redis_key = self._rate_limit_key(scope, key, window_start)

        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.incr(redis_key)
                pipe.expire(redis_key, window_seconds)
                results = await pipe.execute()
            current = int(results[0])
        except redis.RedisError as exc:
            raise SecurityStateUnavailable("Security state store is unavailable") from exc

        allowed = current <= limit
        remaining = max(limit - current, 0)
        retry_after = max(reset_at - now, 1)
        return RateLimitOutcome(
            allowed=allowed,
            limit=limit,
            remaining=remaining,
            retry_after=retry_after,
            reset_at=reset_at,
        )

    async def _exists(self, key: str) -> bool:
        try:
            return bool(await self._client.exists(key))
        except redis.RedisError as exc:
            raise SecurityStateUnavailable("Security state store is unavailable") from exc

    async def _setex_if_ttl(self, key: str, ttl_seconds: int, value: str) -> None:
        ttl = max(int(ttl_seconds), 1)
        try:
            await self._client.set(key, value, ex=ttl)
        except redis.RedisError as exc:
            raise SecurityStateUnavailable("Security state store is unavailable") from exc

    @staticmethod
    def _access_key(jti: str) -> str:
        return f"security:revoked:access:{jti}"

    @staticmethod
    def _refresh_key(jti: str) -> str:
        return f"security:revoked:refresh:{jti}"

    @staticmethod
    def _family_current_key(family_id: str) -> str:
        return f"security:refresh-family:{family_id}:current"

    @staticmethod
    def _family_revoked_key(family_id: str) -> str:
        return f"security:refresh-family:{family_id}:revoked"

    @staticmethod
    def _rate_limit_key(scope: str, key: str, window_start: int) -> str:
        return f"security:ratelimit:{scope}:{key}:{window_start}"


class MemorySecurityState:
    def __init__(self):
        self._access_revocations: dict[str, float] = {}
        self._refresh_revocations: dict[str, float] = {}
        self._refresh_family_current: dict[str, tuple[str, float]] = {}
        self._refresh_family_revoked: dict[str, float] = {}
        self._rate_limits: dict[str, tuple[int, int]] = {}

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def revoke_access_token(self, jti: str, ttl_seconds: int) -> None:
        self._access_revocations[jti] = self._expires_at(ttl_seconds)

    async def is_access_token_revoked(self, jti: str) -> bool:
        return self._is_live(self._access_revocations, jti)

    async def revoke_refresh_token(self, jti: str, ttl_seconds: int) -> None:
        self._refresh_revocations[jti] = self._expires_at(ttl_seconds)

    async def is_refresh_token_revoked(self, jti: str) -> bool:
        return self._is_live(self._refresh_revocations, jti)

    async def set_refresh_family_current(self, family_id: str, refresh_jti: str, ttl_seconds: int) -> None:
        self._refresh_family_current[family_id] = (refresh_jti, self._expires_at(ttl_seconds))

    async def get_refresh_family_current(self, family_id: str) -> str | None:
        record = self._refresh_family_current.get(family_id)
        if not record:
            return None
        value, expires_at = record
        if expires_at <= time.time():
            self._refresh_family_current.pop(family_id, None)
            return None
        return value

    async def revoke_refresh_family(self, family_id: str, ttl_seconds: int) -> None:
        self._refresh_family_revoked[family_id] = self._expires_at(ttl_seconds)

    async def is_refresh_family_revoked(self, family_id: str) -> bool:
        return self._is_live(self._refresh_family_revoked, family_id)

    async def consume_rate_limit(
        self,
        scope: str,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitOutcome:
        now = int(time.time())
        window_start = now - (now % window_seconds)
        reset_at = window_start + window_seconds
        storage_key = f"{scope}:{key}:{window_start}"
        current, expires_at = self._rate_limits.get(storage_key, (0, reset_at))
        if expires_at <= now:
            current = 0
            expires_at = reset_at
        current += 1
        self._rate_limits[storage_key] = (current, expires_at)
        return RateLimitOutcome(
            allowed=current <= limit,
            limit=limit,
            remaining=max(limit - current, 0),
            retry_after=max(reset_at - now, 1),
            reset_at=reset_at,
        )

    @staticmethod
    def _expires_at(ttl_seconds: int) -> float:
        return time.time() + max(int(ttl_seconds), 1)

    @staticmethod
    def _is_live(storage: dict[str, float], key: str) -> bool:
        expires_at = storage.get(key)
        if expires_at is None:
            return False
        if expires_at <= time.time():
            storage.pop(key, None)
            return False
        return True


def build_default_security_state() -> SecurityState:
    if settings.APP_ENV == "test":
        return MemorySecurityState()
    return RedisSecurityState(settings.REDIS_URL)
