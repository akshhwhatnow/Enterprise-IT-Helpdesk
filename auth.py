"""Authentication, Argon2id password hashing, RBAC, and email reset utilities."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import smtplib
from email.message import EmailMessage
from typing import Any, Tuple

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from config import AppConfig

SESSION_COOKIE_NAME = "helpdesk_session"

ROLES: Tuple[str, ...] = ("Admin", "Member")

_PASSWORD_HASHER = PasswordHasher()

_EMAIL_RE = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$"
)

_PASSWORD_MIN_LEN = 8
_PASSWORD_MAX_LEN = 128


def validate_email(value: Any) -> str:
    """Normalize and validate an email address."""
    if not isinstance(value, str):
        raise ValueError("Work email must be a string.")
    normalized = value.strip().lower()
    if not normalized:
        raise ValueError("Work email is required.")
    if len(normalized) > 254 or not _EMAIL_RE.fullmatch(normalized):
        raise ValueError("Please enter a valid work email address.")
    return normalized


def validate_password_strength(value: Any) -> str:
    """Enforce enterprise password complexity requirements."""
    if not isinstance(value, str):
        raise ValueError("Password must be a string.")
    if "\x00" in value:
        raise ValueError("Password contains invalid characters.")
    if len(value) < _PASSWORD_MIN_LEN:
        raise ValueError(f"Password must be at least {_PASSWORD_MIN_LEN} characters long.")
    if len(value) > _PASSWORD_MAX_LEN:
        raise ValueError(f"Password must not exceed {_PASSWORD_MAX_LEN} characters.")

    has_upper = any("A" <= ch <= "Z" for ch in value)
    has_lower = any("a" <= ch <= "z" for ch in value)
    has_digit = any("0" <= ch <= "9" for ch in value)
    has_special = any(not ch.isalnum() and not ch.isspace() for ch in value)

    missing = []
    if not has_upper:
        missing.append("an uppercase letter")
    if not has_lower:
        missing.append("a lowercase letter")
    if not has_digit:
        missing.append("a number")
    if not has_special:
        missing.append("a special character")

    if missing:
        raise ValueError(f"Password must include {', '.join(missing)}.")
    return value


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> Tuple[bool, bool]:
    """Verify a password against an Argon2id hash. Returns (is_valid, needs_rehash)."""
    if not password_hash or not isinstance(password, str):
        return False, False
    try:
        _PASSWORD_HASHER.verify(password_hash, password)
        needs_rehash = _PASSWORD_HASHER.check_needs_rehash(password_hash)
        return True, needs_rehash
    except (VerifyMismatchError, InvalidHashError):
        return False, False


def generate_token(num_bytes: int = 32) -> str:
    """Generate a cryptographically random URL-safe token."""
    return secrets.token_urlsafe(num_bytes)


def hash_token(raw_token: str) -> str:
    """Hash a session or reset token using SHA-256 before database persistence."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    """Compare two strings in constant time."""
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def send_password_reset_email(
    config: AppConfig,
    *,
    recipient_email: str,
    full_name: str,
    reset_url: str,
    expires_minutes: int,
) -> bool:
    """Send password reset instructions via configured SMTP.

    Returns True if delivered, False if outgoing email delivery is not configured.
    """
    if not config.email_configured:
        return False

    msg = EmailMessage()
    msg["Subject"] = "Password Reset — Enterprise IT Helpdesk & Incident Command"
    msg["From"] = config.smtp_from
    msg["To"] = recipient_email
    msg.set_content(
        f"Hello {full_name},\n\n"
        "A password reset was requested for your Enterprise IT Helpdesk & Incident Command account.\n"
        f"Use the single-use link below within {expires_minutes} minutes to choose a new password:\n\n"
        f"{reset_url}\n\n"
        "If you did not request this reset, you can safely ignore this message.\n"
    )

    with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=10) as smtp:
        if config.smtp_use_tls:
            smtp.starttls()
        if config.smtp_user:
            smtp.login(config.smtp_user, config.smtp_password)
        smtp.send_message(msg)
    return True
