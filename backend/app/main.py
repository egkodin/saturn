import asyncio
import time
import uuid
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import settings
from app.core.errors import error_response, http_exception_handler, validation_exception_handler
from app.core.logging import configure_logging, get_logger
from app.core.security import ensure_csrf_cookie, issue_csrf_token, require_valid_csrf, require_valid_origin
from app.db.database import check_database_connection, close_database, database_is_ready, get_session_local
from app.routers import admin, auth, chat, collab, media, notifications, posts, search
from app.services.media import cleanup_media_batch
from app.services.ai import close_ai_client
from app.services.realtime import build_default_realtime_broker
from app.services.security_state import build_default_security_state
from app.services.storage import build_default_storage


configure_logging()
logger = get_logger(__name__)
security_logger = get_logger("app.security")


async def _media_cleanup_loop(app: FastAPI) -> None:
    while True:
        try:
            await cleanup_media_batch(get_session_local(), app.state.storage)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Media cleanup batch failed")
        await asyncio.sleep(30)


def _is_unsafe_api_request(request: Request) -> bool:
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return False
    return request.url.path.startswith("/api/")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.security_state = build_default_security_state()
    app.state.storage = build_default_storage()
    app.state.realtime = build_default_realtime_broker()
    app.state.session_local = get_session_local()
    await check_database_connection()
    await app.state.realtime.start(chat.manager.handle_event)
    cleanup_task = asyncio.create_task(_media_cleanup_loop(app))
    logger.info("Saturn API v%s online", settings.APP_VERSION)
    try:
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task
        await app.state.storage.close()
        await app.state.realtime.close()
        await close_ai_client()
        await app.state.security_state.close()
        await close_database()
        logger.info("Saturn API shutting down")


app = FastAPI(
    title="Saturn API",
    description="Saturn social platform API",
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url=None if settings.APP_ENV == "production" else "/api/docs",
    redoc_url=None if settings.APP_ENV == "production" else "/api/redoc",
    openapi_url=None if settings.APP_ENV == "production" else "/api/openapi.json",
)


async def internal_exception_handler(request: Request, exc: Exception):
    logger.error(
        "Unhandled API error path=%s request_id=%s",
        request.url.path,
        getattr(request.state, "request_id", "unknown"),
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return error_response(
        request,
        status_code=500,
        message="Internal server error",
    )


async def integrity_exception_handler(request: Request, exc: IntegrityError):
    logger.warning(
        "Database constraint conflict path=%s request_id=%s",
        request.url.path,
        getattr(request.state, "request_id", "unknown"),
    )
    return error_response(request, status_code=409, message="Resource conflict")


async def database_unavailable_handler(request: Request, exc: OperationalError):
    logger.error(
        "Database unavailable path=%s request_id=%s",
        request.url.path,
        getattr(request.state, "request_id", "unknown"),
    )
    return error_response(
        request,
        status_code=503,
        message="Database is temporarily unavailable",
    )


app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(IntegrityError, integrity_exception_handler)
app.add_exception_handler(OperationalError, database_unavailable_handler)
app.add_exception_handler(Exception, internal_exception_handler)

app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", settings.CSRF_HEADER_NAME],
    expose_headers=[
        "X-Request-ID",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "Retry-After",
    ],
)


@app.middleware("http")
async def add_request_context(request: Request, call_next):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    start = time.perf_counter()
    try:
        if _is_unsafe_api_request(request):
            require_valid_origin(request)
            require_valid_csrf(request)
        response = await call_next(request)
    except HTTPException as exc:
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        if exc.status_code == 403 and request.url.path.startswith("/api/"):
            security_logger.warning(
                "Security middleware blocked request method=%s path=%s status=%s request_id=%s",
                request.method,
                request.url.path,
                exc.status_code,
                request_id,
            )
        response = error_response(
            request,
            status_code=exc.status_code,
            message=exc.detail if isinstance(exc.detail, str) else "Request failed",
            headers=exc.headers,
        )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time-Ms"] = str(duration_ms)
        return response

    duration_ms = round((time.perf_counter() - start) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = str(duration_ms)
    if not request.cookies.get(settings.CSRF_COOKIE_NAME):
        ensure_csrf_cookie(response, issue_csrf_token())
    logger.info(
        "%s %s -> %s (%sms)",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response


app.include_router(auth.router, prefix="/api")
app.include_router(media.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(posts.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(collab.router, prefix="/api")
app.include_router(search.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")


@app.get("/api/health/live", tags=["system"])
async def health_live():
    return {
        "status": "alive",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
    }


@app.get("/api/health/ready", tags=["system"])
async def health_ready(request: Request):
    database_ready = await database_is_ready()
    try:
        redis_ready = await request.app.state.security_state.ping()
    except Exception:
        redis_ready = False
    try:
        storage_ready = await request.app.state.storage.ready()
    except Exception:
        storage_ready = False
    if not database_ready or not redis_ready or not storage_ready:
        raise HTTPException(status_code=503, detail="Dependencies are not ready")
    return {"status": "ready", "database": True, "redis": True, "storage": True}
