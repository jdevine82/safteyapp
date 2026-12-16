"""Settings read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv(
        "DATABASE_URL", "postgresql+psycopg://postgres@/b2b?host=/tmp/pg&port=5433"))
    # Used to derive the encryption key for stored secrets (ServiceM8 key etc.)
    # and to sign file links. Must be long and random in production.
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", "dev-only-change-me"))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", "./data")))
    base_url: str = field(default_factory=lambda: os.getenv("BASE_URL", "http://localhost:8000"))
    cookie_secure: bool = field(default_factory=lambda: _bool(os.getenv("COOKIE_SECURE"), False))
    worker_session_days: int = field(default_factory=lambda: int(os.getenv("WORKER_SESSION_DAYS", "30")))
    elevated_session_hours: int = field(default_factory=lambda: int(os.getenv("ELEVATED_SESSION_HOURS", "12")))
    admin_idle_minutes: int = field(default_factory=lambda: int(os.getenv("ADMIN_IDLE_MINUTES", "30")))
    servicem8_base: str = field(default_factory=lambda: os.getenv(
        "SERVICEM8_BASE", "https://api.servicem8.com/api_1.0"))
    servicem8_sync_minutes: int = field(default_factory=lambda: int(os.getenv("SERVICEM8_SYNC_MINUTES", "5")))
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", ""))
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: os.getenv("SMTP_USER", ""))
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    smtp_from: str = field(default_factory=lambda: os.getenv("SMTP_FROM", ""))
    vapid_public_key: str = field(default_factory=lambda: os.getenv("VAPID_PUBLIC_KEY", ""))
    vapid_private_key: str = field(default_factory=lambda: os.getenv("VAPID_PRIVATE_KEY", ""))
    vapid_subject: str = field(default_factory=lambda: os.getenv("VAPID_SUBJECT", "mailto:admin@example.com"))
    server_stats_file: Path = field(default_factory=lambda: Path(os.getenv(
        "SERVER_STATS_FILE", "/var/lib/b2b-safety/server-stats.json")))
    run_background: bool = field(default_factory=lambda: _bool(os.getenv("RUN_BACKGROUND"), True))
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_MB", "12")))


settings = Settings()
