from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote_plus, urlparse

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER_SECRET_KEYS = {
    "your-super-secret-jwt-key-change-in-production-min-32-chars",
    "replace-with-random-string-at-least-32-chars",
    "replace-this-with-output-of-openssl-rand-hex-32",
    "change-me-change-me-change-me-change-me",
}
MINIO_DEVELOPMENT_DEFAULT = "minioadmin"
DEVELOPMENT_DATABASE_PASSWORDS = {"saturnpass", "saturnpass_change_me"}


class Settings(BaseSettings):
    APP_NAME: str = "Saturn"
    APP_VERSION: str = "0.1.0"
    APP_ENV: Literal["development", "test", "production"] = "development"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = "logs"
    MEDIA_DIR: str = "media"
    PRIVATE_MEDIA_DIR: str = "private_media"
    MAX_AVATAR_UPLOAD_BYTES: int = 5 * 1024 * 1024
    MAX_CHAT_IMAGE_UPLOAD_BYTES: int = 10 * 1024 * 1024
    MAX_POST_IMAGE_UPLOAD_BYTES: int = 10 * 1024 * 1024
    MAX_IMAGE_PIXELS: int = 25_000_000
    MAX_IMAGE_DIMENSION: int = 8000
    MEDIA_PENDING_TTL_SECONDS: int = 60 * 60
    MEDIA_UNATTACHED_TTL_SECONDS: int = 24 * 60 * 60

    SECRET_KEY: str = ""
    ALGORITHM: Literal["HS256"] = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    ACCESS_COOKIE_NAME: str = "saturn_access"
    REFRESH_COOKIE_NAME: str = "saturn_refresh"
    CSRF_COOKIE_NAME: str = "saturn_csrf"
    CSRF_HEADER_NAME: str = "X-CSRF-Token"
    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    COOKIE_DOMAIN: Optional[str] = None

    AI_PROVIDER: str = "zveno"
    AI_API_KEY: Optional[str] = None
    AI_MODEL: str = ""
    AI_BASE_URL: str = "https://api.zveno.ai/v1/chat/completions"
    AI_SITE_URL: str = "http://localhost"
    AI_APP_NAME: str = "Saturn"
    FRONTEND_URL: str = "http://localhost"
    FRONTEND_EXTRA_ORIGINS: str = ""
    TRUSTED_HOSTS: str = ""
    TRUSTED_PROXY_IPS: str = "127.0.0.1,::1"
    REDIS_URL: str = "redis://redis:6379"
    WS_MAX_CONNECTIONS_PER_USER: int = 5
    WS_CONNECTION_LEASE_TTL_SECONDS: int = 90

    S3_ENDPOINT_URL: Optional[str] = "http://minio:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "saturn-media"
    S3_REGION: str = "us-east-1"
    S3_USE_SSL: bool = False

    AI_DAILY_REQUEST_LIMIT_PER_USER: int = 20
    AI_DAILY_REQUEST_LIMIT_GLOBAL: int = 200
    AI_MAX_CONCURRENT_PER_USER: int = 1
    AI_MAX_CONCURRENT_GLOBAL: int = 4
    AI_MAX_CONTEXT_CHARS: int = 40_000
    AI_MAX_OUTPUT_TOKENS: int = 8192
    MAX_COLLAB_CONTENT_CHARS: int = 20_000

    DATABASE_URL: Optional[str] = None
    POSTGRES_USER: str = "saturn"
    POSTGRES_PASSWORD: str = "saturnpass"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "saturn_db"
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def database_url(self) -> str:
        if self.DATABASE_URL:
            return self.DATABASE_URL

        return (
            "postgresql+asyncpg://"
            f"{quote_plus(self.POSTGRES_USER)}:{quote_plus(self.POSTGRES_PASSWORD)}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def cors_origins(self) -> list[str]:
        base_origins = [self.FRONTEND_URL]
        if self.APP_ENV != "production":
            base_origins.extend(
                [
                    "http://localhost",
                    "http://localhost:80",
                    "http://localhost:3000",
                    "http://127.0.0.1",
                    "http://127.0.0.1:3000",
                ]
            )
        extra_origins = [
            origin.strip()
            for origin in self.FRONTEND_EXTRA_ORIGINS.split(",")
            if origin.strip()
        ]
        return list(dict.fromkeys(base_origins + extra_origins))

    @property
    def trusted_proxy_ips(self) -> set[str]:
        return {
            address.strip()
            for address in self.TRUSTED_PROXY_IPS.split(",")
            if address.strip()
        }

    @property
    def allowed_hosts(self) -> list[str]:
        hosts: list[str] = []
        for host in (item.strip() for item in self.TRUSTED_HOSTS.split(",")):
            if host and host not in hosts:
                hosts.append(host)
        for origin in self.cors_origins:
            parsed = urlparse(origin)
            if parsed.hostname and parsed.hostname not in hosts:
                hosts.append(parsed.hostname)
        if self.COOKIE_DOMAIN:
            cookie_host = self.COOKIE_DOMAIN.lstrip(".")
            if cookie_host and cookie_host not in hosts:
                hosts.append(cookie_host)
        if self.APP_ENV != "production":
            for host in ("localhost", "127.0.0.1", "testserver"):
                if host not in hosts:
                    hosts.append(host)
        return hosts

    @property
    def logs_path(self) -> Path:
        return BACKEND_ROOT / self.LOG_DIR

    @property
    def media_path(self) -> Path:
        return BACKEND_ROOT / self.MEDIA_DIR

    @property
    def private_media_path(self) -> Path:
        return BACKEND_ROOT / self.PRIVATE_MEDIA_DIR

    @field_validator("LOG_LEVEL")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        return value.upper()

    @model_validator(mode="after")
    def validate_security(self) -> "Settings":
        positive_settings = (
            "ACCESS_TOKEN_EXPIRE_MINUTES",
            "REFRESH_TOKEN_EXPIRE_DAYS",
            "MAX_AVATAR_UPLOAD_BYTES",
            "MAX_CHAT_IMAGE_UPLOAD_BYTES",
            "MAX_POST_IMAGE_UPLOAD_BYTES",
            "MAX_IMAGE_PIXELS",
            "MAX_IMAGE_DIMENSION",
            "MEDIA_PENDING_TTL_SECONDS",
            "MEDIA_UNATTACHED_TTL_SECONDS",
            "WS_MAX_CONNECTIONS_PER_USER",
            "WS_CONNECTION_LEASE_TTL_SECONDS",
            "AI_DAILY_REQUEST_LIMIT_PER_USER",
            "AI_DAILY_REQUEST_LIMIT_GLOBAL",
            "AI_MAX_CONCURRENT_PER_USER",
            "AI_MAX_CONCURRENT_GLOBAL",
            "AI_MAX_CONTEXT_CHARS",
            "AI_MAX_OUTPUT_TOKENS",
            "MAX_COLLAB_CONTENT_CHARS",
            "DB_POOL_SIZE",
        )
        for name in positive_settings:
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.DB_MAX_OVERFLOW < 0:
            raise ValueError("DB_MAX_OVERFLOW must not be negative")
        if self.WS_MAX_CONNECTIONS_PER_USER > 5:
            raise ValueError("WS_MAX_CONNECTIONS_PER_USER must not exceed 5")
        if self.AI_MAX_OUTPUT_TOKENS > 8192:
            raise ValueError("AI_MAX_OUTPUT_TOKENS must not exceed 8192")
        if self.AI_MAX_CONTEXT_CHARS > 40_000:
            raise ValueError("AI_MAX_CONTEXT_CHARS must not exceed 40000")
        if self.MAX_COLLAB_CONTENT_CHARS > 20_000:
            raise ValueError("MAX_COLLAB_CONTENT_CHARS must not exceed 20000")
        if not self.S3_BUCKET.strip():
            raise ValueError("S3_BUCKET must be configured")
        if not self.SECRET_KEY or len(self.SECRET_KEY) < 32:
            raise ValueError("SECRET_KEY must be set to a strong value at least 32 characters long")
        if self.SECRET_KEY.strip().lower() in PLACEHOLDER_SECRET_KEYS:
            raise ValueError("SECRET_KEY must not use a documented placeholder value")
        if self.APP_ENV == "production" and not self.COOKIE_SECURE:
            raise ValueError("COOKIE_SECURE must be enabled when APP_ENV is 'production'")
        if self.APP_ENV == "production":
            local_hosts = {"localhost", "127.0.0.1", "::1"}
            for origin in self.cors_origins:
                parsed = urlparse(origin)
                if parsed.hostname in local_hosts:
                    raise ValueError("Production FRONTEND_URL/FRONTEND_EXTRA_ORIGINS must not use localhost")
                if parsed.scheme != "https":
                    raise ValueError("Production frontend origins must use HTTPS")
            if self.S3_ENDPOINT_URL:
                s3_endpoint = urlparse(self.S3_ENDPOINT_URL)
                if s3_endpoint.scheme != "https":
                    raise ValueError("Production S3_ENDPOINT_URL must use HTTPS")
            if not self.S3_USE_SSL:
                raise ValueError("S3_USE_SSL must be enabled in production")
            if not self.S3_BUCKET.strip() or not self.S3_ACCESS_KEY.strip() or not self.S3_SECRET_KEY.strip():
                raise ValueError("Production S3 bucket and credentials must be configured")
            if (
                self.S3_ACCESS_KEY == MINIO_DEVELOPMENT_DEFAULT
                or self.S3_SECRET_KEY == MINIO_DEVELOPMENT_DEFAULT
            ):
                raise ValueError("Production S3 credentials must not use development defaults")
            if self.AI_API_KEY and urlparse(self.AI_BASE_URL).scheme != "https":
                raise ValueError("Production AI_BASE_URL must use HTTPS")
            if self.AI_API_KEY and urlparse(self.AI_SITE_URL).scheme != "https":
                raise ValueError("Production AI_SITE_URL must use HTTPS")
            database_password = (
                urlparse(self.DATABASE_URL).password
                if self.DATABASE_URL
                else self.POSTGRES_PASSWORD
            )
            if not database_password or database_password in DEVELOPMENT_DATABASE_PASSWORDS:
                raise ValueError("Production database credentials must not use development defaults")
        if self.COOKIE_SAMESITE == "none" and not self.COOKIE_SECURE:
            raise ValueError("COOKIE_SECURE must be enabled when COOKIE_SAMESITE is 'none'")
        return self


settings = Settings()
