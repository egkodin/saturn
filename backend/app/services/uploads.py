from __future__ import annotations

from pathlib import Path
from typing import Callable
from uuid import uuid4

from fastapi import HTTPException, UploadFile


CHUNK_SIZE = 1024 * 1024


async def save_limited_upload(
    file: UploadFile,
    *,
    destination: Path,
    max_bytes: int,
    allowed_types: dict[str, str],
    looks_like_declared_type: Callable[[bytes, str], bool],
    invalid_type_detail: str,
    empty_detail: str,
    too_large_detail: str,
    invalid_format_detail: str,
) -> None:
    content_type = file.content_type or ""
    if content_type not in allowed_types:
        raise HTTPException(status_code=400, detail=invalid_type_detail)

    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_name(f".{destination.name}.{uuid4().hex}.tmp")
    total_bytes = 0

    try:
        with temp_path.open("wb") as output:
            while True:
                chunk = await file.read(CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(status_code=400, detail=too_large_detail)
                output.write(chunk)

        if total_bytes == 0:
            raise HTTPException(status_code=400, detail=empty_detail)

        with temp_path.open("rb") as input_file:
            header = input_file.read(32)
        if not looks_like_declared_type(header, content_type):
            raise HTTPException(status_code=400, detail=invalid_format_detail)

        temp_path.replace(destination)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
