import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.core.security import ensure_csrf_cookie, issue_csrf_token, require_valid_csrf, require_valid_origin
from app.db.database import apply_configured_admins, check_database_connection
from app.routers import admin, auth, chat, collab, notifications, posts, search
from app.services.security_state import build_default_security_state


configure_logging()
logger = get_logger(__name__)
security_logger = get_logger("app.security")
settings.media_path.mkdir(parents=True, exist_ok=True)
settings.private_media_path.mkdir(parents=True, exist_ok=True)


def _is_unsafe_api_request(request: Request) -> bool:
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return False
    return request.url.path.startswith("/api/")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.security_state = build_default_security_state()
    await check_database_connection()
    await apply_configured_admins()
    logger.info("Saturn API v%s online", settings.APP_VERSION)
    try:
        yield
    finally:
        await app.state.security_state.close()
        logger.info("Saturn API shutting down")


app = FastAPI(
    title="Saturn API",
    description="Saturn social platform API",
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)
app.mount("/api/media", StaticFiles(directory=str(settings.media_path)), name="media")

app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_request_context(request: Request, call_next):
    request_id = str(uuid.uuid4())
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
        response = JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers or None,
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
app.include_router(admin.router, prefix="/api")
app.include_router(posts.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(collab.router, prefix="/api")
app.include_router(search.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")


@app.get("/api/health", tags=["system"])
async def health():
    return {
        "status": "online",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
    }
