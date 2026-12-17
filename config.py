"""Runtime configuration for Enterprise IT Helpdesk & Incident Command."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


@dataclass(frozen=True)
class AppConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    db_path: Path = BASE_DIR / "helpdesk.db"
    static_dir: Path = BASE_DIR / "static"
    log_level: str = "INFO"
    max_body_bytes: int = 65_536
    rate_limit_rpm: int = 120
    seed_demo_data: bool = True

    # Authentication & session settings
    session_ttl_hours: int = 24
    remember_ttl_days: int = 30
    reset_token_ttl_minutes: int = 30
    cookie_secure: str = "auto"  # "auto", "true", or "false"
    app_base_url: str = ""
    admin_email: str = ""

    # Message retention (Product 7A)
    message_retention_days: int = 90
    retention_warning_days: int = 14

    # Outgoing SMTP email delivery (optional; required for sending reset emails)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True

    @property
    def email_configured(self) -> bool:
        return bool(self.smtp_host.strip() and self.smtp_from.strip())

    @classmethod
    def from_env(cls) -> "AppConfig":
        return cls(
            host=os.environ.get("HELPDESK_HOST", "127.0.0.1"),
            port=int(os.environ.get("HELPDESK_PORT", "8000")),
            db_path=Path(os.environ.get("HELPDESK_DB_PATH", str(BASE_DIR / "helpdesk.db"))),
            static_dir=Path(os.environ.get("HELPDESK_STATIC_DIR", str(BASE_DIR / "static"))),
            log_level=os.environ.get("HELPDESK_LOG_LEVEL", "INFO").upper(),
            max_body_bytes=int(os.environ.get("HELPDESK_MAX_BODY_BYTES", "65536")),
            rate_limit_rpm=int(os.environ.get("HELPDESK_RATE_LIMIT_RPM", "120")),
            seed_demo_data=_env_bool("HELPDESK_SEED_DEMO", True),
            session_ttl_hours=max(1, int(os.environ.get("HELPDESK_SESSION_TTL_HOURS", "24"))),
            remember_ttl_days=max(1, int(os.environ.get("HELPDESK_REMEMBER_TTL_DAYS", "30"))),
            reset_token_ttl_minutes=max(5, int(os.environ.get("HELPDESK_RESET_TOKEN_TTL_MINUTES", "30"))),
            cookie_secure=os.environ.get("HELPDESK_COOKIE_SECURE", "auto").strip().lower(),
            app_base_url=os.environ.get("HELPDESK_APP_BASE_URL", "").strip().rstrip("/"),
            admin_email=os.environ.get("HELPDESK_ADMIN_EMAIL", "").strip().lower(),
            message_retention_days=max(1, int(os.environ.get("HELPDESK_MESSAGE_RETENTION_DAYS", "90"))),
            retention_warning_days=max(1, int(os.environ.get("HELPDESK_RETENTION_WARNING_DAYS", "14"))),
            smtp_host=os.environ.get("HELPDESK_SMTP_HOST", "").strip(),
            smtp_port=int(os.environ.get("HELPDESK_SMTP_PORT", "587")),
            smtp_user=os.environ.get("HELPDESK_SMTP_USER", "").strip(),
            smtp_password=os.environ.get("HELPDESK_SMTP_PASSWORD", ""),
            smtp_from=os.environ.get("HELPDESK_SMTP_FROM", "").strip(),
            smtp_use_tls=_env_bool("HELPDESK_SMTP_USE_TLS", True),
        )
