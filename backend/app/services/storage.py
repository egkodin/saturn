from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import AsyncIterator, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import settings


class StorageUnavailable(RuntimeError):
    pass


class ObjectStorage(Protocol):
    async def close(self) -> None: ...

    async def ready(self) -> bool: ...

    async def put(self, key: str, payload: bytes, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def stream(self, key: str) -> "StoredObject": ...


@dataclass
class StoredObject:
    content_type: str
    size: int
    body: AsyncIterator[bytes]


class S3ObjectStorage:
    def __init__(self) -> None:
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION,
            use_ssl=settings.S3_USE_SSL,
            config=Config(
                connect_timeout=3,
                read_timeout=10,
                retries={"mode": "standard", "max_attempts": 3},
                signature_version="s3v4",
            ),
        )

    async def close(self) -> None:
        await asyncio.to_thread(self._client.close)

    async def ready(self) -> bool:
        try:
            await asyncio.to_thread(self._client.head_bucket, Bucket=settings.S3_BUCKET)
            return True
        except (BotoCoreError, ClientError, OSError):
            return False

    async def put(self, key: str, payload: bytes, content_type: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.put_object,
                Bucket=settings.S3_BUCKET,
                Key=key,
                Body=payload,
                ContentType=content_type,
            )
        except (BotoCoreError, ClientError, OSError) as exc:
            raise StorageUnavailable("Media storage is unavailable") from exc

    async def delete(self, key: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.delete_object,
                Bucket=settings.S3_BUCKET,
                Key=key,
            )
        except (BotoCoreError, ClientError, OSError) as exc:
            raise StorageUnavailable("Media storage is unavailable") from exc

    async def stream(self, key: str) -> StoredObject:
        try:
            response = await asyncio.to_thread(
                self._client.get_object,
                Bucket=settings.S3_BUCKET,
                Key=key,
            )
        except (BotoCoreError, ClientError, OSError) as exc:
            raise StorageUnavailable("Media storage is unavailable") from exc
        body = response["Body"]

        async def chunks() -> AsyncIterator[bytes]:
            try:
                while chunk := await asyncio.to_thread(body.read, 64 * 1024):
                    yield chunk
            finally:
                await asyncio.to_thread(body.close)

        return StoredObject(
            content_type=response.get("ContentType") or "application/octet-stream",
            size=int(response.get("ContentLength") or 0),
            body=chunks(),
        )


class MemoryObjectStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def close(self) -> None:
        return None

    async def ready(self) -> bool:
        return True

    async def put(self, key: str, payload: bytes, content_type: str) -> None:
        self.objects[key] = (payload, content_type)

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    async def stream(self, key: str) -> StoredObject:
        try:
            payload, content_type = self.objects[key]
        except KeyError as exc:
            raise StorageUnavailable("Media object is missing") from exc

        async def chunks() -> AsyncIterator[bytes]:
            yield payload

        return StoredObject(content_type=content_type, size=len(payload), body=chunks())


def build_default_storage() -> ObjectStorage:
    if settings.APP_ENV == "test":
        return MemoryObjectStorage()
    return S3ObjectStorage()
