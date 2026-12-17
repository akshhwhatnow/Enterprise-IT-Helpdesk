"""Runtime configuration for Enterprise IT Helpdesk & Incident Command."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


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
            seed_demo_data=os.environ.get("HELPDESK_SEED_DEMO", "1").lower() not in ("0", "false", "no"),
        )
