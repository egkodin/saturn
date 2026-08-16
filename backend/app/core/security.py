from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlparse
from uuid import uuid4

import bcrypt
import jwt
from fastapi import Cookie, Depends, HTTPException, Request, Response, WebSocket, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.database import get_db
from app.services.security_state import SecurityStateUnavailable


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("ascii"))
    except (TypeError, ValueError, UnicodeError):
        return False


def create_access_token(user_id: int, expires_delta: Optional[timedelta] = None) -> tuple[str, dict[str, Any]]:
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    claims = {
        "sub": str(user_id),
        "exp": expire,
        "type": "access",
        "jti": uuid4().hex,
    }
    return jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.ALGORITHM), claims


def create_refresh_token(
    user_id: int,
    *,
    family_id: Optional[str] = None,
) -> tuple[str, dict[str, Any]]:
    expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    claims = {
        "sub": str(user_id),
        "exp": expire,
        "type": "refresh",
        "jti": uuid4().hex,
        "family_id": family_id or uuid4().hex,
    }
    return jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.ALGORITHM), claims


def decode_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return payload
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc


def issue_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def apply_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
) -> None:
    common_kwargs = {
        "secure": settings.COOKIE_SECURE,
        "samesite": settings.COOKIE_SAMESITE,
        "domain": settings.COOKIE_DOMAIN,
        "path": "/",
    }
    response.set_cookie(
        key=settings.ACCESS_COOKIE_NAME,
        value=access_token,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        **common_kwargs,
    )
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        httponly=True,
        **common_kwargs,
    )
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        httponly=False,
        **common_kwargs,
    )


def ensure_csrf_cookie(response: Response, csrf_token: str) -> None:
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        httponly=False,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        domain=settings.COOKIE_DOMAIN,
        path="/",
    )


def clear_auth_cookies(response: Response) -> None:
    for cookie_name in (
        settings.ACCESS_COOKIE_NAME,
        settings.REFRESH_COOKIE_NAME,
        settings.CSRF_COOKIE_NAME,
    ):
        response.delete_cookie(
            key=cookie_name,
            domain=settings.COOKIE_DOMAIN,
            path="/",
            samesite=settings.COOKIE_SAMESITE,
            secure=settings.COOKIE_SECURE,
        )


def get_request_token(
    access_cookie: Optional[str] = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
) -> str:
    if not access_cookie:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return access_cookie


def get_websocket_token(websocket: WebSocket) -> Optional[str]:
    return websocket.cookies.get(settings.ACCESS_COOKIE_NAME)


def token_ttl_seconds(payload: dict[str, Any]) -> int:
    exp = payload.get("exp")
    if isinstance(exp, datetime):
        exp_ts = int(exp.timestamp())
    elif isinstance(exp, (float, int)):
        exp_ts = int(exp)
    else:
        raise HTTPException(status_code=401, detail="Invalid token payload")
    return max(exp_ts - int(datetime.now(timezone.utc).timestamp()), 1)


def get_token_jti(payload: dict[str, Any]) -> str:
    jti = str(payload.get("jti") or "").strip()
    if not jti:
        raise HTTPException(status_code=401, detail="Invalid token payload")
    return jti


def get_refresh_family_id(payload: dict[str, Any]) -> str:
    family_id = str(payload.get("family_id") or "").strip()
    if not family_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")
    return family_id


def get_csrf_request_header(request: Request) -> str:
    return request.headers.get(settings.CSRF_HEADER_NAME, "")


def normalized_origin(value: str) -> str:
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError("Invalid origin")
    return f"{parsed.scheme}://{parsed.netloc}"


def trusted_origins_for_request(request: Request) -> set[str]:
    configured = {
        normalized_origin(origin)
        for origin in settings.cors_origins
        if origin.strip()
    }
    if settings.APP_ENV != "production":
        configured.add(normalized_origin(str(request.base_url).rstrip("/")))
    return configured


def trusted_origins_for_host(host_url: str) -> set[str]:
    configured = {
        normalized_origin(origin)
        for origin in settings.cors_origins
        if origin.strip()
    }
    if settings.APP_ENV != "production":
        configured.add(normalized_origin(host_url.rstrip("/")))
    return configured


def extract_origin_or_referer(request: Request) -> str:
    origin = request.headers.get("origin")
    if origin:
        try:
            return normalized_origin(origin)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Origin validation failed") from exc
    referer = request.headers.get("referer")
    if referer:
        try:
            return normalized_origin(referer)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Origin validation failed") from exc
    raise HTTPException(status_code=403, detail="Origin validation failed")


def require_valid_origin(request: Request) -> None:
    request_origin = extract_origin_or_referer(request)
    if request_origin not in trusted_origins_for_request(request):
        raise HTTPException(status_code=403, detail="Origin validation failed")


def require_valid_websocket_origin(websocket: WebSocket) -> None:
    origin = websocket.headers.get("origin")
    if not origin:
        raise HTTPException(status_code=403, detail="Origin validation failed")
    try:
        request_origin = normalized_origin(origin)
        scheme = "https" if websocket.url.scheme == "wss" else "http"
        host_origin = normalized_origin(f"{scheme}://{websocket.headers.get('host', '')}")
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Origin validation failed") from exc
    if request_origin not in trusted_origins_for_host(host_origin):
        raise HTTPException(status_code=403, detail="Origin validation failed")


def require_valid_csrf(request: Request) -> None:
    csrf_cookie = request.cookies.get(settings.CSRF_COOKIE_NAME)
    csrf_header = get_csrf_request_header(request)
    if not csrf_cookie or not csrf_header or not secrets.compare_digest(csrf_cookie, csrf_header):
        raise HTTPException(status_code=403, detail="CSRF validation failed")


async def _load_active_user(db: AsyncSession, user_id: int):
    from sqlalchemy import select

    from app.models.user import User

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="User is deactivated")
    return user


async def get_current_user(
    request: Request,
    token: str = Depends(get_request_token),
    db: AsyncSession = Depends(get_db),
):
    payload = decode_token(token)
    if payload.get("type") != "access":
        raise HTTPException(status_code=401, detail="Invalid token type")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    try:
        if await request.app.state.security_state.is_access_token_revoked(get_token_jti(payload)):
            raise HTTPException(status_code=401, detail="Session expired")
    except SecurityStateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc

    return await _load_active_user(db, int(user_id))


async def get_current_admin(current_user=Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


async def get_optional_current_user(
    request: Request,
    access_cookie: Optional[str] = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
):
    if not access_cookie:
        return None
    try:
        payload = decode_token(access_cookie)
        if payload.get("type") != "access":
            return None
        if await request.app.state.security_state.is_access_token_revoked(get_token_jti(payload)):
            return None
        user_id = payload.get("sub")
        if not user_id:
            return None
        return await _load_active_user(db, int(user_id))
    except (HTTPException, SecurityStateUnavailable):
        return None


async def get_current_user_ws(token: str, db: AsyncSession, security_state) -> Optional[object]:
    try:
        payload = decode_token(token)
        if payload.get("type") != "access":
            return None
        if await security_state.is_access_token_revoked(get_token_jti(payload)):
            return None
        user_id = payload.get("sub")
        if not user_id:
            return None
        return await _load_active_user(db, int(user_id))
    except (HTTPException, SecurityStateUnavailable):
        return None
