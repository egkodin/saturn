from __future__ import annotations

import asyncio
import json
import time
from contextlib import suppress
from typing import Awaitable, Callable, Protocol
from uuid import uuid4

import redis.asyncio as redis

from app.core.config import settings
from app.core.logging import get_logger


logger = get_logger(__name__)
EventHandler = Callable[[dict], Awaitable[None]]
CHANNEL = "saturn:realtime"
ACQUIRE_LEASE_SCRIPT = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[3]) then
    return 0
end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[4])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[5]))
return 1
"""
RENEW_LEASE_SCRIPT = """
local expires_at = redis.call('ZSCORE', KEYS[1], ARGV[2])
if not expires_at or tonumber(expires_at) <= tonumber(ARGV[1]) then
    redis.call('ZREM', KEYS[1], ARGV[2])
    return 0
end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[2])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[4]))
return 1
"""


class RealtimeUnavailable(RuntimeError):
    pass


class RealtimeBroker(Protocol):
    async def start(self, handler: EventHandler) -> None: ...

    async def close(self) -> None: ...

    async def publish(self, event: dict) -> None: ...

    async def acquire_connection(self, user_id: int, connection_id: str) -> bool: ...

    async def renew_connection(self, user_id: int, connection_id: str) -> bool: ...

    async def release_connection(self, user_id: int, connection_id: str) -> None: ...


class RedisRealtimeBroker:
    def __init__(self, redis_url: str) -> None:
        self.instance_id = uuid4().hex
        self._client = redis.from_url(redis_url, decode_responses=True)
        self._pubsub = self._client.pubsub()
        self._handler: EventHandler | None = None
        self._task: asyncio.Task | None = None
        self._acquire_script = self._client.register_script(ACQUIRE_LEASE_SCRIPT)
        self._renew_script = self._client.register_script(RENEW_LEASE_SCRIPT)

    async def start(self, handler: EventHandler) -> None:
        self._handler = handler
        await self._pubsub.subscribe(CHANNEL)
        self._task = asyncio.create_task(self._listen())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        await self._pubsub.aclose()
        await self._client.aclose()

    async def publish(self, event: dict) -> None:
        if self._handler is None:
            raise RealtimeUnavailable("Realtime broker is not started")
        envelope = {**event, "source_instance": self.instance_id}
        await self._handler(envelope)
        try:
            await self._client.publish(CHANNEL, json.dumps(envelope, separators=(",", ":")))
        except redis.RedisError as exc:
            raise RealtimeUnavailable("Realtime broker is unavailable") from exc

    async def acquire_connection(self, user_id: int, connection_id: str) -> bool:
        now = int(time.time())
        ttl = settings.WS_CONNECTION_LEASE_TTL_SECONDS
        try:
            result = await self._acquire_script(
                keys=[self._lease_key(user_id)],
                args=[now, now + ttl, settings.WS_MAX_CONNECTIONS_PER_USER, connection_id, ttl * 2],
            )
            return bool(int(result))
        except redis.RedisError as exc:
            raise RealtimeUnavailable("Realtime broker is unavailable") from exc

    async def renew_connection(self, user_id: int, connection_id: str) -> bool:
        now = int(time.time())
        ttl = settings.WS_CONNECTION_LEASE_TTL_SECONDS
        try:
            result = await self._renew_script(
                keys=[self._lease_key(user_id)],
                args=[now, connection_id, now + ttl, ttl * 2],
            )
            return bool(int(result))
        except redis.RedisError as exc:
            raise RealtimeUnavailable("Realtime broker is unavailable") from exc

    async def release_connection(self, user_id: int, connection_id: str) -> None:
        try:
            await self._client.zrem(self._lease_key(user_id), connection_id)
        except redis.RedisError as exc:
            raise RealtimeUnavailable("Realtime broker is unavailable") from exc

    async def _listen(self) -> None:
        while True:
            try:
                message = await self._pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=1,
                )
                if not message:
                    await asyncio.sleep(0.05)
                    continue
                event = json.loads(message["data"])
                if event.get("source_instance") != self.instance_id and self._handler:
                    await self._handler(event)
            except asyncio.CancelledError:
                raise
            except (redis.RedisError, json.JSONDecodeError, TypeError):
                logger.exception("Realtime subscriber failed")
                await asyncio.sleep(1)

    @staticmethod
    def _lease_key(user_id: int) -> str:
        return f"saturn:ws:user:{user_id}"


class MemoryRealtimeBroker:
    def __init__(self) -> None:
        self._handler: EventHandler | None = None
        self._leases: dict[int, dict[str, float]] = {}

    async def start(self, handler: EventHandler) -> None:
        self._handler = handler

    async def close(self) -> None:
        self._leases.clear()

    async def publish(self, event: dict) -> None:
        if self._handler:
            await self._handler(event)

    async def acquire_connection(self, user_id: int, connection_id: str) -> bool:
        now = time.time()
        leases = self._leases.setdefault(user_id, {})
        leases = {key: expiry for key, expiry in leases.items() if expiry > now}
        self._leases[user_id] = leases
        if len(leases) >= settings.WS_MAX_CONNECTIONS_PER_USER:
            return False
        leases[connection_id] = now + settings.WS_CONNECTION_LEASE_TTL_SECONDS
        return True

    async def renew_connection(self, user_id: int, connection_id: str) -> bool:
        leases = self._leases.get(user_id, {})
        expires_at = leases.get(connection_id)
        if expires_at is None or expires_at <= time.time():
            leases.pop(connection_id, None)
            return False
        leases[connection_id] = time.time() + settings.WS_CONNECTION_LEASE_TTL_SECONDS
        return True

    async def release_connection(self, user_id: int, connection_id: str) -> None:
        self._leases.get(user_id, {}).pop(connection_id, None)


def build_default_realtime_broker() -> RealtimeBroker:
    if settings.APP_ENV == "test":
        return MemoryRealtimeBroker()
    return RedisRealtimeBroker(settings.REDIS_URL)
