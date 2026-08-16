from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime

from fastapi import HTTPException

from app.core.config import settings


def encode_cursor(created_at: datetime, item_id: int) -> str:
    payload = json.dumps(
        {"created_at": created_at.isoformat(), "id": item_id},
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(settings.SECRET_KEY.encode("utf-8"), payload, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(payload + signature).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> tuple[datetime, int] | None:
    if not cursor:
        return None
    if len(cursor) > 512:
        raise HTTPException(status_code=422, detail="Invalid pagination cursor")
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload, signature = raw[:-16], raw[-16:]
        expected = hmac.new(settings.SECRET_KEY.encode("utf-8"), payload, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        decoded = json.loads(payload)
        return datetime.fromisoformat(decoded["created_at"]), int(decoded["id"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=422, detail="Invalid pagination cursor") from None
