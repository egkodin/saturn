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
    CHAT_TEMP_UPLOAD_TTL_SECONDS: int = 60 * 60 * 6
    ADMIN_USERNAMES: str = ""

    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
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
    REDIS_URL: str = "redis://redis:6379"

    DATABASE_URL: Optional[str] = None
    POSTGRES_USER: str = "saturn"
    POSTGRES_PASSWORD: str = "saturnpass"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "saturn_db"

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
    def admin_usernames(self) -> set[str]:
        return {
            username.strip().lower()
            for username in self.ADMIN_USERNAMES.split(",")
            if username.strip()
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
        if self.COOKIE_SAMESITE == "none" and not self.COOKIE_SECURE:
            raise ValueError("COOKIE_SECURE must be enabled when COOKIE_SAMESITE is 'none'")
        return self


settings = Settings()
