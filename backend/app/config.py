"""Application configuration.

Every value comes from the environment. Nothing secret has a usable default: the
production guard in ``Settings.model_post_init`` refuses to boot with placeholder
secrets when ``ENVIRONMENT=production``.
"""

from __future__ import annotations

import secrets
from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET_PLACEHOLDER = "change-me-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------------------------------------------------------------- general
    APP_NAME: str = "AstraSocial"
    ENVIRONMENT: Literal["development", "test", "staging", "production"] = "development"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"
    PUBLIC_BASE_URL: str = "http://localhost:8000"
    FRONTEND_BASE_URL: str = "http://localhost:3000"

    # ---------------------------------------------------------------- database
    DATABASE_URL: PostgresDsn = Field(  # type: ignore[assignment]
        default="postgresql+asyncpg://astra:astra@localhost:5432/astrasocial"
    )
    DATABASE_REPLICA_URL: PostgresDsn | None = None
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE_SECONDS: int = 1800
    DB_ECHO: bool = False
    DB_STATEMENT_CACHE_SIZE: int = 256

    # ---------------------------------------------------------------- redis
    REDIS_URL: RedisDsn = Field(default="redis://localhost:6379/0")  # type: ignore[assignment]
    REDIS_CACHE_DB: int = 1
    CELERY_BROKER_URL: str = "redis://localhost:6379/2"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/3"

    # ---------------------------------------------------------------- security
    SECRET_KEY: str = DEV_SECRET_PLACEHOLDER
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_TTL_MINUTES: int = 15
    REFRESH_TOKEN_TTL_DAYS: int = 30
    OTP_TTL_MINUTES: int = 10
    PASSWORD_RESET_TTL_MINUTES: int = 30
    ARGON2_TIME_COST: int = 3
    ARGON2_MEMORY_COST: int = 65536
    ARGON2_PARALLELISM: int = 2
    MAX_FAILED_LOGINS: int = 8
    ACCOUNT_LOCKOUT_MINUTES: int = 15
    ACCOUNT_DELETION_GRACE_DAYS: int = 30
    RECOVERY_CODE_COUNT: int = 10

    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:8000"]
    TRUSTED_HOSTS: list[str] = ["*"]
    CSP_POLICY: str = (
        "default-src 'self'; img-src 'self' data: blob: https:; "
        "media-src 'self' blob: https:; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss: https:; "
        "font-src 'self' data:; frame-ancestors 'none'; base-uri 'self'"
    )
    HSTS_MAX_AGE: int = 31536000

    # ---------------------------------------------------------------- rate limits
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_DEFAULT: str = "600/60"  # requests / seconds
    RATE_LIMIT_AUTH: str = "10/60"
    RATE_LIMIT_WRITE: str = "120/60"
    RATE_LIMIT_SEARCH: str = "60/60"
    RATE_LIMIT_UPLOAD: str = "30/60"

    # ---------------------------------------------------------------- object storage
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_PUBLIC_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "astraadmin"
    S3_SECRET_KEY: str = DEV_SECRET_PLACEHOLDER
    S3_BUCKET: str = "astrasocial"
    S3_REGION: str = "us-east-1"
    S3_USE_SSL: bool = False
    PRESIGNED_URL_TTL_SECONDS: int = 900
    MEDIA_URL_SIGNING_TTL_SECONDS: int = 3600

    MAX_IMAGE_BYTES: int = 25 * 1024 * 1024
    MAX_VIDEO_BYTES: int = 2 * 1024 * 1024 * 1024
    MAX_FILE_BYTES: int = 2 * 1024 * 1024 * 1024
    MAX_AVATAR_BYTES: int = 8 * 1024 * 1024
    UPLOAD_CHUNK_BYTES: int = 8 * 1024 * 1024
    ALLOWED_IMAGE_MIMES: list[str] = [
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/avif",
        "image/gif",
    ]
    ALLOWED_VIDEO_MIMES: list[str] = ["video/mp4", "video/quicktime", "video/webm"]
    ALLOWED_AUDIO_MIMES: list[str] = [
        "audio/mpeg",
        "audio/ogg",
        "audio/mp4",
        "audio/wav",
        "audio/webm",
    ]

    HLS_LADDER: list[int] = [240, 480, 720, 1080]
    IMAGE_RENDITIONS: list[int] = [160, 320, 640, 1080, 1440]
    FFMPEG_BINARY: str = "ffmpeg"
    FFPROBE_BINARY: str = "ffprobe"

    # ---------------------------------------------------------------- search
    MEILI_URL: str = "http://localhost:7700"
    MEILI_MASTER_KEY: str = DEV_SECRET_PLACEHOLDER
    SEARCH_ENABLED: bool = True

    # ---------------------------------------------------------------- feed ranking
    FANOUT_CELEBRITY_THRESHOLD: int = 10_000
    FANOUT_BATCH_SIZE: int = 5_000
    TIMELINE_CACHE_LENGTH: int = 1_000
    FEED_PAGE_SIZE: int = 20
    FEED_HALF_LIFE_HOURS: float = 18.0
    FEED_W_RECENCY: float = 1.0
    FEED_W_AFFINITY: float = 0.8
    FEED_W_ENGAGEMENT: float = 0.35
    FEED_W_TYPE: float = 0.1
    FEED_W_SEEN_PENALTY: float = 0.6
    FEED_MAX_PER_AUTHOR: int = 3
    FEED_SUGGESTED_RATIO: float = 0.15
    AFFINITY_WINDOW_DAYS: int = 30

    # ---------------------------------------------------------------- realtime
    WS_HEARTBEAT_SECONDS: int = 25
    WS_IDLE_TIMEOUT_SECONDS: int = 60
    WS_SEND_QUEUE_SIZE: int = 256
    WS_MAX_TOPICS_PER_SOCKET: int = 500
    PRESENCE_TTL_SECONDS: int = 45
    TYPING_TTL_SECONDS: int = 6

    # ---------------------------------------------------------------- limits
    MAX_CAROUSEL_ITEMS: int = 10
    MAX_CAPTION_LENGTH: int = 2_200
    MAX_MESSAGE_LENGTH: int = 4_096
    MAX_GROUP_MEMBERS: int = 200_000
    MAX_PINNED_POSTS: int = 3
    MAX_CLOSE_FRIENDS: int = 200
    STORY_TTL_HOURS: int = 24
    DEFAULT_PAGE_SIZE: int = 20
    MAX_PAGE_SIZE: int = 100

    # ---------------------------------------------------------------- notifications
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""
    VAPID_SUBJECT: str = "mailto:ops@astrasocial.example"
    NOTIFICATION_BATCH_WINDOW_SECONDS: int = 300

    # ---------------------------------------------------------------- payments
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    STRIPE_PUBLISHABLE_KEY: str = ""
    PLATFORM_FEE_BPS: int = 1000  # 10 %

    # ---------------------------------------------------------------- oauth
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    APPLE_CLIENT_ID: str = ""
    APPLE_TEAM_ID: str = ""
    APPLE_KEY_ID: str = ""
    APPLE_PRIVATE_KEY: str = ""

    # ---------------------------------------------------------------- email
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "AstraSocial <no-reply@astrasocial.example>"
    SMTP_TLS: bool = False
    EMAIL_ENABLED: bool = False

    # ---------------------------------------------------------------- observability
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = True
    METRICS_ENABLED: bool = True
    OTEL_ENABLED: bool = False
    OTEL_EXPORTER_OTLP_ENDPOINT: str = ""
    SENTRY_DSN: str = ""
    TRACE_SAMPLE_RATE: float = 0.1

    # ---------------------------------------------------------------- moderation
    NSFW_SCORE_THRESHOLD: float = 0.85
    SPAM_SCORE_THRESHOLD: float = 0.90
    MALWARE_SCAN_ENABLED: bool = False

    # ---------------------------------------------------------------- i18n
    DEFAULT_LOCALE: str = "en"
    SUPPORTED_LOCALES: list[str] = ["en", "fa"]
    DEFAULT_TIMEZONE: str = "UTC"

    @field_validator("CORS_ORIGINS", "TRUSTED_HOSTS", "SUPPORTED_LOCALES", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """Accept both a JSON array and a plain comma-separated env string."""
        if isinstance(value, str) and not value.strip().startswith("["):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    def model_post_init(self, _context: object) -> None:
        if self.ENVIRONMENT != "production":
            return
        placeholders = {
            name
            for name in ("SECRET_KEY", "S3_SECRET_KEY", "MEILI_MASTER_KEY")
            if getattr(self, name) == DEV_SECRET_PLACEHOLDER
        }
        if placeholders:
            raise RuntimeError(
                "Refusing to start in production with placeholder secrets: "
                + ", ".join(sorted(placeholders))
            )
        if "*" in self.CORS_ORIGINS:
            raise RuntimeError("Wildcard CORS origin is not allowed in production")

    # ---------------------------------------------------------------- helpers
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    @property
    def is_test(self) -> bool:
        return self.ENVIRONMENT == "test"

    @property
    def sync_database_url(self) -> str:
        """Alembic and other sync tooling need a blocking driver (psycopg 3)."""
        return str(self.DATABASE_URL).replace("+asyncpg", "+psycopg")

    @property
    def cache_redis_url(self) -> str:
        base = str(self.REDIS_URL).rsplit("/", 1)[0]
        return f"{base}/{self.REDIS_CACHE_DB}"

    def new_secret(self) -> str:
        return secrets.token_urlsafe(48)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
