"""Production SQLite shared data store for Products 7A and 8A with Auth, RBAC, and Retention."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from auth import (
    ROLES,
    generate_token,
    hash_password,
    hash_token,
    validate_email,
    validate_password_strength,
    verify_password,
)
from triage import CHANNELS, normalize_language, priority_rank, triage_ticket

VALID_CHANNEL_IDS = {ch["id"] for ch in CHANNELS}
VALID_STATUSES = ("Open", "In Progress", "Resolved")

MAX_AUTHOR_LEN = 60
MAX_DESCRIPTION_LEN = 2000
MAX_MESSAGE_LEN = 2000
MAX_REQUEST_ID_LEN = 128
MAX_JOB_TITLE_LEN = 80
MAX_DEPARTMENT_LEN = 80

SCHEMA_VERSION = 2

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class DuplicateEmailError(ValueError):
    pass


class AuthError(ValueError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso(dt: Optional[datetime] = None) -> str:
    target = dt or utc_now()
    return target.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_iso(value: str) -> datetime:
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def sanitize_text(value: Any, *, field_name: str, max_len: int, allow_newlines: bool = True) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = _CONTROL_CHARS_RE.sub("", value)
    if not allow_newlines:
        cleaned = cleaned.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    cleaned = cleaned.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} exceeds maximum length of {max_len} characters.")
    return cleaned


def sanitize_optional_text(value: Any, *, field_name: str, max_len: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = _CONTROL_CHARS_RE.sub("", value).replace("\r", " ").replace("\n", " ").replace("\t", " ").strip()
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} exceeds maximum length of {max_len} characters.")
    return cleaned


def sanitize_request_id(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("client_request_id must be a string.")
    cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REQUEST_ID_LEN:
        raise ValueError(f"client_request_id exceeds {MAX_REQUEST_ID_LEN} characters.")
    return cleaned


def format_ticket_message_content(
    ticket_id: str,
    description: str,
    category: str,
    priority: str,
    author: str,
    created_at: str,
) -> str:
    """Build the canonical formatted message text published to 7A channels."""
    oncall_prefix = "@oncall HIGH PRIORITY INCIDENT — " if priority == "High" else ""
    return (
        f"{oncall_prefix}[{ticket_id}] ({priority} | {category}) "
        f"Reported by {author} at {created_at}: {description}"
    )


class HelpdeskStore:
    """Thread-safe, ACID-transactional shared SQLite store for 7A and 8A."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        seed_demo: bool = True,
        retention_days: int = 90,
        retention_warning_days: int = 14,
        session_ttl_hours: int = 24,
        remember_ttl_days: int = 30,
        reset_token_ttl_minutes: int = 30,
        admin_email: str = "",
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_days = max(1, int(retention_days))
        self.retention_warning_days = max(1, int(retention_warning_days))
        self.session_ttl_hours = max(1, int(session_ttl_hours))
        self.remember_ttl_days = max(1, int(remember_ttl_days))
        self.reset_token_ttl_minutes = max(5, int(reset_token_ttl_minutes))
        self.admin_email = (admin_email or "").strip().lower()

        self._lock = threading.RLock()
        self._started_monotonic = time.monotonic()
        self._init_db()
        if seed_demo:
            self._seed_if_empty()
        self.purge_expired_messages()

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            self.db_path,
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("BEGIN IMMEDIATE;" if write else "BEGIN;")
            try:
                yield conn
                if conn.in_transaction:
                    conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock:
            conn = sqlite3.connect(
                self.db_path,
                timeout=10.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA busy_timeout=5000;")
                conn.execute("PRAGMA foreign_keys=ON;")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY,
                        applied_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS app_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS tickets (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        ticket_id TEXT NOT NULL UNIQUE,
                        client_request_id TEXT UNIQUE,
                        author TEXT NOT NULL,
                        description TEXT NOT NULL,
                        category TEXT NOT NULL CHECK(category IN ('Password','Network','Software','Billing','Other')),
                        priority TEXT NOT NULL CHECK(priority IN ('High','Medium','Low')),
                        status TEXT NOT NULL DEFAULT 'Open' CHECK(status IN ('Open','In Progress','Resolved')),
                        channel_id TEXT NOT NULL CHECK(channel_id IN ('it-help','network-ops','access-password','billing-software')),
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        channel_id TEXT NOT NULL CHECK(channel_id IN ('it-help','network-ops','access-password','billing-software')),
                        client_request_id TEXT UNIQUE,
                        author TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        is_ticket_notification INTEGER NOT NULL DEFAULT 0,
                        ticket_id TEXT UNIQUE,
                        ticket_category TEXT,
                        ticket_priority TEXT,
                        ticket_description TEXT,
                        has_oncall INTEGER NOT NULL DEFAULT 0
                    );

                    CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
                    CREATE INDEX IF NOT EXISTS idx_tickets_priority_seq ON tickets(priority, seq DESC);
                    CREATE INDEX IF NOT EXISTS idx_messages_channel_created ON messages(channel_id, created_at ASC, id ASC);
                    """
                )
                self._migrate_to_v2(conn)
                conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (1, utc_now_iso()),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, utc_now_iso()),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO app_meta (key, value) VALUES ('state_version', '1')"
                )
            finally:
                conn.close()

    def _migrate_to_v2(self, conn: sqlite3.Connection) -> None:
        """Add auth, RBAC, multilingual, and retention columns/tables non-destructively."""
        ticket_cols = {row["name"] for row in conn.execute("PRAGMA table_info(tickets)").fetchall()}
        if "created_by_user_id" not in ticket_cols:
            conn.execute("ALTER TABLE tickets ADD COLUMN created_by_user_id INTEGER")
        if "language" not in ticket_cols:
            conn.execute("ALTER TABLE tickets ADD COLUMN language TEXT NOT NULL DEFAULT 'en'")
        if "is_demo" not in ticket_cols:
            conn.execute("ALTER TABLE tickets ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")

        message_cols = {row["name"] for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
        if "created_by_user_id" not in message_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN created_by_user_id INTEGER")
        if "is_demo" not in message_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")

        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'Member' CHECK(role IN ('Admin','Member')),
                job_title TEXT NOT NULL DEFAULT '',
                department TEXT NOT NULL DEFAULT '',
                preferred_language TEXT NOT NULL DEFAULT 'en' CHECK(preferred_language IN ('en','hi','kn','ur')),
                notify_mentions INTEGER NOT NULL DEFAULT 1,
                notify_retention INTEGER NOT NULL DEFAULT 1,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_hash TEXT NOT NULL UNIQUE,
                csrf_token TEXT NOT NULL,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                remember_me INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_user_id INTEGER,
                action TEXT NOT NULL,
                target TEXT,
                detail TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_messages_created_at ON messages(created_at ASC);
            CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);
            CREATE INDEX IF NOT EXISTS idx_reset_tokens_user ON password_reset_tokens(user_id);
            CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC, id DESC);
            """
        )

    def _bump_state_version(self, conn: sqlite3.Connection) -> int:
        conn.execute(
            "UPDATE app_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'state_version'"
        )
        row = conn.execute("SELECT value FROM app_meta WHERE key = 'state_version'").fetchone()
        return int(row["value"]) if row else 1

    def _write_audit(
        self,
        conn: sqlite3.Connection,
        *,
        actor_user_id: Optional[int],
        action: str,
        target: str = "",
        detail: str = "",
    ) -> None:
        conn.execute(
            """
            INSERT INTO audit_logs (actor_user_id, action, target, detail, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (actor_user_id, action, target, detail, utc_now_iso()),
        )

    def _seed_if_empty(self) -> None:
        with self._lock, self._connect(write=True) as conn:
            ticket_count = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            if ticket_count > 0 or msg_count > 0:
                return

            now = utc_now()

            def ts(minutes_ago: int) -> str:
                return (now - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")

            starter_messages = [
                (
                    "it-help",
                    "IT Dispatch",
                    "Morning team — general IT support intake is open. Tag @oncall for urgent escalations or @alex for hardware requests.",
                    ts(140),
                ),
                (
                    "network-ops",
                    "Alex Rivera",
                    "Monitoring switch telemetry on Buildings A & B. Ping @netops if you see packet loss.",
                    ts(135),
                ),
                (
                    "access-password",
                    "Identity Admin",
                    "MFA hardware key enrollment window is active today. Mention @iam-team for manual token resets.",
                    ts(130),
                ),
                (
                    "billing-software",
                    "Finance IT",
                    "Q4 SaaS license renewals are under review. Tag @procurement for invoice approvals.",
                    ts(125),
                ),
            ]
            for channel_id, author, content, created_at in starter_messages:
                self._insert_message_tx(conn, channel_id, author, content, created_at, is_demo=True)

            seeded_tickets = [
                {
                    "author": "Marcus Vance",
                    "description": "Core router failure causing entire network down across Building A — critical outage affecting all users.",
                    "status": "In Progress",
                    "created_at": ts(95),
                    "language": "en",
                },
                {
                    "author": "Elena Rostova",
                    "description": "Urgent security incident: SSO authentication gateway returning 500 errors and executive accounts locked.",
                    "status": "Open",
                    "created_at": ts(75),
                    "language": "en",
                },
                {
                    "author": "Priya Nair",
                    "description": "VPN keeps dropping on Floor 3 every 15 minutes during client video calls.",
                    "status": "Open",
                    "created_at": ts(60),
                    "language": "en",
                },
                {
                    "author": "Devon Brooks",
                    "description": "Desktop Salesforce plugin application keeps crashing with an error after today's update.",
                    "status": "In Progress",
                    "created_at": ts(48),
                    "language": "en",
                },
                {
                    "author": "Hannah Kim",
                    "description": "Duplicate charge on our Q4 cloud analytics subscription invoice — vendor payment failed.",
                    "status": "Open",
                    "created_at": ts(35),
                    "language": "en",
                },
                {
                    "author": "Liam O'Connor",
                    "description": "How do I reset my MFA recovery password codes before switching to a new phone?",
                    "status": "Open",
                    "created_at": ts(22),
                    "language": "en",
                },
                {
                    "author": "Chloe Bennett",
                    "description": "Request for a spare USB-C docking station and HDMI cable for Conference Room 4B.",
                    "status": "Open",
                    "created_at": ts(12),
                    "language": "en",
                },
            ]
            for item in seeded_tickets:
                self._create_ticket_tx(
                    conn,
                    author=item["author"],
                    description=item["description"],
                    language=item["language"],
                    status=item["status"],
                    created_at=item["created_at"],
                    is_demo=True,
                )

            followup_messages = [
                (
                    "network-ops",
                    "Alex Rivera",
                    "@oncall acknowledged INC-1001 — failing over Building A core router to backup link. @marcus please confirm Floor 2 connectivity.",
                    ts(88),
                ),
                (
                    "network-ops",
                    "Marcus Vance",
                    "@alex Floor 2 is back online, still seeing intermittent drops on Floor 3 APs.",
                    ts(55),
                ),
                (
                    "access-password",
                    "Identity Admin",
                    "@oncall investigating SSO auth cluster logs for INC-1002 now. @elena we are rotating the gateway cert.",
                    ts(70),
                ),
                (
                    "billing-software",
                    "Finance IT",
                    "@hannah reviewing the duplicate invoice charge on INC-1005 and @devon checking the Salesforce rollback package.",
                    ts(30),
                ),
                (
                    "it-help",
                    "IT Dispatch",
                    "@chloe we have a spare USB-C dock staged at Desk 12 for Conference Room 4B.",
                    ts(8),
                ),
            ]
            for channel_id, author, content, created_at in followup_messages:
                self._insert_message_tx(conn, channel_id, author, content, created_at, is_demo=True)

    # =========================================================================
    # ROW MAPPERS
    # =========================================================================
    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": int(row["id"]),
            "full_name": row["full_name"],
            "email": row["email"],
            "role": row["role"],
            "job_title": row["job_title"] or "",
            "department": row["department"] or "",
            "preferred_language": row["preferred_language"] or "en",
            "notify_mentions": bool(row["notify_mentions"]),
            "notify_retention": bool(row["notify_retention"]),
            "is_active": bool(row["is_active"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_ticket(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "seq": row["seq"],
            "ticket_id": row["ticket_id"],
            "author": row["author"],
            "description": row["description"],
            "category": row["category"],
            "priority": row["priority"],
            "status": row["status"],
            "channel_id": row["channel_id"],
            "language": row["language"] or "en",
            "created_by_user_id": row["created_by_user_id"],
            "is_demo": bool(row["is_demo"]),
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "channel_id": row["channel_id"],
            "author": row["author"],
            "content": row["content"],
            "created_at": row["created_at"],
            "is_ticket_notification": bool(row["is_ticket_notification"]),
            "ticket_id": row["ticket_id"],
            "ticket_category": row["ticket_category"],
            "ticket_priority": row["ticket_priority"],
            "ticket_description": row["ticket_description"],
            "has_oncall": bool(row["has_oncall"]),
            "created_by_user_id": row["created_by_user_id"],
            "is_demo": bool(row["is_demo"]),
        }

    # =========================================================================
    # AUTHENTICATION, SESSIONS, PROFILE & RBAC
    # =========================================================================
    def _create_session_tx(
        self,
        conn: sqlite3.Connection,
        user_id: int,
        *,
        remember_me: bool = False,
    ) -> Dict[str, Any]:
        now = utc_now()
        delta = (
            timedelta(days=self.remember_ttl_days)
            if remember_me
            else timedelta(hours=self.session_ttl_hours)
        )
        now_iso = utc_now_iso(now)
        expires_iso = utc_now_iso(now + delta)

        raw_token = generate_token(32)
        csrf_token = generate_token(24)

        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso,))
        conn.execute(
            """
            INSERT INTO sessions (token_hash, csrf_token, user_id, remember_me, expires_at, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                hash_token(raw_token),
                csrf_token,
                user_id,
                1 if remember_me else 0,
                expires_iso,
                now_iso,
                now_iso,
            ),
        )
        return {
            "session_token": raw_token,
            "csrf_token": csrf_token,
            "expires_at": expires_iso,
            "remember_me": bool(remember_me),
            "max_age_seconds": int(delta.total_seconds()),
        }

    def register_user(
        self,
        *,
        full_name: Any,
        email: Any,
        password: Any,
        confirm_password: Any,
        accepted_terms: Any,
        remember_me: bool = False,
    ) -> Dict[str, Any]:
        clean_name = sanitize_text(
            full_name,
            field_name="Full name",
            max_len=MAX_AUTHOR_LEN,
            allow_newlines=False,
        )
        clean_email = validate_email(email)
        clean_password = validate_password_strength(password)
        if not isinstance(confirm_password, str) or clean_password != confirm_password:
            raise ValueError("Passwords do not match.")
        if not accepted_terms:
            raise ValueError("You must agree to the Terms of Service and Security Policy.")

        pw_hash = hash_password(clean_password)
        now_iso = utc_now_iso()

        with self._lock, self._connect(write=True) as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE lower(email) = ?",
                (clean_email,),
            ).fetchone()
            if existing:
                raise DuplicateEmailError("An account with this work email already exists.")

            user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if user_count == 0 or (self.admin_email and clean_email == self.admin_email):
                role = "Admin"
            else:
                role = "Member"

            cur = conn.execute(
                """
                INSERT INTO users (
                    full_name, email, password_hash, role,
                    job_title, department, preferred_language,
                    notify_mentions, notify_retention, is_active,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, '', '', 'en', 1, 1, 1, ?, ?)
                """,
                (clean_name, clean_email, pw_hash, role, now_iso, now_iso),
            )
            user_id = int(cur.lastrowid)
            session_info = self._create_session_tx(conn, user_id, remember_me=remember_me)
            self._write_audit(
                conn,
                actor_user_id=user_id,
                action="user_registered",
                target=clean_email,
                detail=f"Registered with role={role}",
            )
            user_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return {
                "user": self._row_to_user(user_row),
                **session_info,
            }

    def authenticate_user(
        self,
        *,
        email: Any,
        password: Any,
        remember_me: bool = False,
    ) -> Dict[str, Any]:
        clean_email = validate_email(email)
        if not isinstance(password, str) or not password:
            raise AuthError("Password is required.")

        with self._lock, self._connect(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE lower(email) = ?",
                (clean_email,),
            ).fetchone()
            if not row:
                raise AuthError("Invalid work email or password.")

            valid, needs_rehash = verify_password(row["password_hash"], password)
            if not valid:
                self._write_audit(
                    conn,
                    actor_user_id=int(row["id"]),
                    action="login_failed",
                    target=clean_email,
                    detail="Invalid password attempt",
                )
                raise AuthError("Invalid work email or password.")

            if not row["is_active"]:
                raise AuthError("This account is deactivated. Contact a workspace administrator.")

            if needs_rehash:
                conn.execute(
                    "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                    (hash_password(password), utc_now_iso(), row["id"]),
                )

            session_info = self._create_session_tx(conn, int(row["id"]), remember_me=bool(remember_me))
            self._write_audit(
                conn,
                actor_user_id=int(row["id"]),
                action="user_login",
                target=clean_email,
                detail=f"remember_me={bool(remember_me)}",
            )
            refreshed = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
            return {
                "user": self._row_to_user(refreshed),
                **session_info,
            }

    def get_session_context(self, raw_session_token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not raw_session_token or not isinstance(raw_session_token, str):
            return None
        token_hash = hash_token(raw_session_token.strip())
        now_iso = utc_now_iso()

        with self._lock, self._connect(write=False) as conn:
            row = conn.execute(
                """
                SELECT
                    s.id AS session_id,
                    s.csrf_token,
                    s.remember_me,
                    s.expires_at,
                    u.*
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] <= now_iso or not row["is_active"]:
                # Delete expired/inactive session in write tx below.
                expired = True
            else:
                expired = False

        if expired:
            with self._lock, self._connect(write=True) as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return None

        return {
            "user": self._row_to_user(row),
            "csrf_token": row["csrf_token"],
            "remember_me": bool(row["remember_me"]),
            "expires_at": row["expires_at"],
        }

    def logout_session(self, raw_session_token: Optional[str]) -> None:
        if not raw_session_token or not isinstance(raw_session_token, str):
            return
        token_hash = hash_token(raw_session_token.strip())
        with self._lock, self._connect(write=True) as conn:
            row = conn.execute(
                "SELECT user_id FROM sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            if row:
                self._write_audit(
                    conn,
                    actor_user_id=int(row["user_id"]),
                    action="user_logout",
                    target=f"user:{row['user_id']}",
                )

    def create_password_reset_token(self, email: Any) -> Optional[Dict[str, Any]]:
        clean_email = validate_email(email)
        now = utc_now()
        now_iso = utc_now_iso(now)
        expires_iso = utc_now_iso(now + timedelta(minutes=self.reset_token_ttl_minutes))

        with self._lock, self._connect(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE lower(email) = ?",
                (clean_email,),
            ).fetchone()
            if not row or not row["is_active"]:
                return None

            user_id = int(row["id"])
            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now_iso, user_id),
            )
            raw_token = generate_token(32)
            conn.execute(
                """
                INSERT INTO password_reset_tokens (user_id, token_hash, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, hash_token(raw_token), expires_iso, now_iso),
            )
            self._write_audit(
                conn,
                actor_user_id=user_id,
                action="password_reset_requested",
                target=clean_email,
            )
            return {
                "user": self._row_to_user(row),
                "raw_token": raw_token,
                "expires_at": expires_iso,
            }

    def reset_password_with_token(
        self,
        *,
        token: Any,
        new_password: Any,
        confirm_password: Any,
    ) -> Dict[str, Any]:
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Password reset token is required.")
        clean_password = validate_password_strength(new_password)
        if not isinstance(confirm_password, str) or clean_password != confirm_password:
            raise ValueError("Passwords do not match.")

        token_hash = hash_token(token.strip())
        now_iso = utc_now_iso()

        with self._lock, self._connect(write=True) as conn:
            row = conn.execute(
                """
                SELECT rt.id AS token_id, rt.user_id, rt.expires_at, rt.used_at, u.email, u.is_active
                FROM password_reset_tokens rt
                JOIN users u ON u.id = rt.user_id
                WHERE rt.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                raise ValueError("Password reset link is invalid or has expired.")
            if row["used_at"] is not None:
                raise ValueError("This password reset link has already been used.")
            if row["expires_at"] <= now_iso:
                raise ValueError("This password reset link has expired. Request a new reset link.")
            if not row["is_active"]:
                raise ValueError("This account is deactivated.")

            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE id = ?",
                (now_iso, row["token_id"]),
            )
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (hash_password(clean_password), now_iso, row["user_id"]),
            )
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
            self._write_audit(
                conn,
                actor_user_id=int(row["user_id"]),
                action="password_reset_completed",
                target=row["email"],
            )
            return {"email": row["email"]}

    def update_profile(
        self,
        user_id: int,
        *,
        full_name: Any,
        job_title: Any = "",
        department: Any = "",
        preferred_language: Any = "en",
        notify_mentions: Any = True,
        notify_retention: Any = True,
    ) -> Dict[str, Any]:
        clean_name = sanitize_text(
            full_name,
            field_name="Full name",
            max_len=MAX_AUTHOR_LEN,
            allow_newlines=False,
        )
        clean_title = sanitize_optional_text(job_title, field_name="Job title", max_len=MAX_JOB_TITLE_LEN)
        clean_dept = sanitize_optional_text(department, field_name="Department", max_len=MAX_DEPARTMENT_LEN)
        clean_lang = normalize_language(preferred_language)
        now_iso = utc_now_iso()

        with self._lock, self._connect(write=True) as conn:
            cur = conn.execute(
                """
                UPDATE users
                SET full_name = ?, job_title = ?, department = ?,
                    preferred_language = ?, notify_mentions = ?, notify_retention = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    clean_name,
                    clean_title,
                    clean_dept,
                    clean_lang,
                    1 if bool(notify_mentions) else 0,
                    1 if bool(notify_retention) else 0,
                    now_iso,
                    user_id,
                ),
            )
            if cur.rowcount == 0:
                raise KeyError("User account not found.")
            self._write_audit(
                conn,
                actor_user_id=user_id,
                action="profile_updated",
                target=f"user:{user_id}",
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self._row_to_user(row)

    def change_password(
        self,
        user_id: int,
        *,
        current_password: Any,
        new_password: Any,
        confirm_password: Any,
        keep_session_token: Optional[str] = None,
    ) -> None:
        if not isinstance(current_password, str) or not current_password:
            raise AuthError("Current password is required.")
        clean_new = validate_password_strength(new_password)
        if not isinstance(confirm_password, str) or clean_new != confirm_password:
            raise ValueError("New passwords do not match.")
        if current_password == clean_new:
            raise ValueError("New password must be different from your current password.")

        with self._lock, self._connect(write=True) as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise KeyError("User account not found.")
            valid, _ = verify_password(row["password_hash"], current_password)
            if not valid:
                raise AuthError("Current password is incorrect.")

            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (hash_password(clean_new), utc_now_iso(), user_id),
            )
            if keep_session_token:
                conn.execute(
                    "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                    (user_id, hash_token(keep_session_token)),
                )
            else:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            self._write_audit(
                conn,
                actor_user_id=user_id,
                action="password_changed",
                target=row["email"],
            )

    def list_users(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect(write=False) as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC, id ASC").fetchall()
            return [self._row_to_user(r) for r in rows]

    def update_user_role(
        self,
        *,
        target_user_id: int,
        new_role: Any,
        actor_user_id: int,
    ) -> Dict[str, Any]:
        if not isinstance(new_role, str) or new_role not in ROLES:
            raise ValueError(f"Invalid role. Must be one of: {', '.join(ROLES)}")

        with self._lock, self._connect(write=True) as conn:
            target = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
            if not target:
                raise KeyError("User not found.")

            if target["role"] == "Admin" and new_role != "Admin" and target["is_active"]:
                admin_count = conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'Admin' AND is_active = 1"
                ).fetchone()[0]
                if admin_count <= 1:
                    raise ValueError("Cannot demote the last active workspace Administrator.")

            conn.execute(
                "UPDATE users SET role = ?, updated_at = ? WHERE id = ?",
                (new_role, utc_now_iso(), target_user_id),
            )
            self._write_audit(
                conn,
                actor_user_id=actor_user_id,
                action="role_updated",
                target=target["email"],
                detail=f"{target['role']} -> {new_role}",
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
            return self._row_to_user(updated)

    def update_user_active(
        self,
        *,
        target_user_id: int,
        is_active: Any,
        actor_user_id: int,
    ) -> Dict[str, Any]:
        if not isinstance(is_active, bool):
            raise ValueError("is_active must be a boolean.")
        if target_user_id == actor_user_id and not is_active:
            raise ValueError("You cannot deactivate your own active administrator account.")

        with self._lock, self._connect(write=True) as conn:
            target = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
            if not target:
                raise KeyError("User not found.")

            if target["role"] == "Admin" and target["is_active"] and not is_active:
                admin_count = conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'Admin' AND is_active = 1"
                ).fetchone()[0]
                if admin_count <= 1:
                    raise ValueError("Cannot deactivate the last active workspace Administrator.")

            conn.execute(
                "UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?",
                (1 if is_active else 0, utc_now_iso(), target_user_id),
            )
            if not is_active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (target_user_id,))
            self._write_audit(
                conn,
                actor_user_id=actor_user_id,
                action="user_status_updated",
                target=target["email"],
                detail=f"is_active={is_active}",
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
            return self._row_to_user(updated)

    def list_audit_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(200, int(limit)))
        with self._lock, self._connect(write=False) as conn:
            rows = conn.execute(
                """
                SELECT a.*, u.full_name AS actor_name, u.email AS actor_email
                FROM audit_logs a
                LEFT JOIN users u ON u.id = a.actor_user_id
                ORDER BY a.id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "actor_user_id": r["actor_user_id"],
                    "actor_name": r["actor_name"] or "System",
                    "actor_email": r["actor_email"] or "",
                    "action": r["action"],
                    "target": r["target"] or "",
                    "detail": r["detail"] or "",
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    # =========================================================================
    # MESSAGE RETENTION (90 DAYS) & CHANNEL EXPORT (PRODUCT 7A)
    # =========================================================================
    def purge_expired_messages(
        self,
        *,
        now: Optional[datetime] = None,
        actor_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Automatically delete messages older than retention_days (default 90 days)."""
        now_dt = now.astimezone(timezone.utc) if now else utc_now()
        cutoff_dt = now_dt - timedelta(days=self.retention_days)
        cutoff_iso = utc_now_iso(cutoff_dt)

        with self._lock, self._connect(write=True) as conn:
            # Also clean up expired sessions & stale reset tokens opportunistically.
            now_iso = utc_now_iso(now_dt)
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso,))
            conn.execute(
                "DELETE FROM password_reset_tokens WHERE expires_at <= ? AND used_at IS NULL",
                (now_iso,),
            )

            rows = conn.execute("SELECT id, created_at FROM messages").fetchall()
            expired_ids: List[int] = []
            for row in rows:
                try:
                    msg_dt = parse_utc_iso(row["created_at"])
                except ValueError:
                    continue
                if msg_dt <= cutoff_dt:
                    expired_ids.append(int(row["id"]))

            deleted_count = 0
            if expired_ids:
                placeholders = ",".join("?" for _ in expired_ids)
                cur = conn.execute(
                    f"DELETE FROM messages WHERE id IN ({placeholders})",
                    expired_ids,
                )
                deleted_count = cur.rowcount
                if deleted_count > 0:
                    self._bump_state_version(conn)
                    self._write_audit(
                        conn,
                        actor_user_id=actor_user_id,
                        action="retention_purge",
                        target="messages",
                        detail=f"Auto-deleted {deleted_count} message(s) older than {self.retention_days} days.",
                    )

            return {
                "deleted_count": deleted_count,
                "retention_days": self.retention_days,
                "cutoff_at": cutoff_iso,
                "checked_at": now_iso,
            }

    def _build_retention_policy(
        self,
        messages_by_channel: Dict[str, List[Dict[str, Any]]],
        now_dt: datetime,
    ) -> Dict[str, Any]:
        warn_threshold_days = max(0, self.retention_days - self.retention_warning_days)
        warn_cutoff = now_dt - timedelta(days=warn_threshold_days)

        expiring_by_channel: Dict[str, Dict[str, Any]] = {}
        expiring_total = 0

        for ch in CHANNELS:
            ch_id = ch["id"]
            msgs = messages_by_channel.get(ch_id, [])
            expiring_count = 0
            oldest_expires_at: Optional[datetime] = None

            for msg in msgs:
                try:
                    created_dt = parse_utc_iso(msg["created_at"])
                except ValueError:
                    continue
                if created_dt <= warn_cutoff:
                    expiring_count += 1
                    expires_at = created_dt + timedelta(days=self.retention_days)
                    if oldest_expires_at is None or expires_at < oldest_expires_at:
                        oldest_expires_at = expires_at

            expiring_total += expiring_count
            days_left: Optional[int] = None
            if oldest_expires_at is not None:
                seconds_left = max(0.0, (oldest_expires_at - now_dt).total_seconds())
                days_left = max(0, int(math.ceil(seconds_left / 86400.0)))

            expiring_by_channel[ch_id] = {
                "count": expiring_count,
                "oldest_expires_in_days": days_left,
                "oldest_expires_at": utc_now_iso(oldest_expires_at) if oldest_expires_at else None,
            }

        return {
            "retention_days": self.retention_days,
            "warning_window_days": self.retention_warning_days,
            "expiring_soon_total": expiring_total,
            "expiring_by_channel": expiring_by_channel,
        }

    def export_channel_messages(
        self,
        channel_id: str,
        fmt: str,
        *,
        exported_by: str,
    ) -> Tuple[bytes, str, str]:
        if not isinstance(channel_id, str) or channel_id not in VALID_CHANNEL_IDS:
            raise ValueError(f"Unknown channel '{channel_id}'.")
        fmt_clean = (fmt or "json").strip().lower()
        if fmt_clean not in ("json", "txt"):
            raise ValueError("Export format must be 'json' or 'txt'.")

        self.purge_expired_messages()

        channel_meta = next((c for c in CHANNELS if c["id"] == channel_id), {"id": channel_id, "name": channel_id, "description": ""})
        exported_at = utc_now_iso()
        date_slug = exported_at[:10]

        with self._lock, self._connect(write=False) as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE channel_id = ? ORDER BY created_at ASC, id ASC",
                (channel_id,),
            ).fetchall()
            messages = [self._row_to_message(r) for r in rows]

        if fmt_clean == "json":
            payload = {
                "product": "Enterprise IT Helpdesk & Incident Command (Product 7A)",
                "channel": channel_meta,
                "retention_policy_days": self.retention_days,
                "exported_at": exported_at,
                "exported_by": exported_by,
                "message_count": len(messages),
                "messages": messages,
            }
            content_bytes = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
            return (
                content_bytes,
                "application/json; charset=utf-8",
                f"{channel_id}-history-{date_slug}.json",
            )

        lines = [
            "Enterprise IT Helpdesk & Incident Command — Channel Chat Export",
            f"Channel: #{channel_meta['name']} ({channel_meta.get('description', '')})",
            f"Retention Policy: Messages are automatically deleted after {self.retention_days} days.",
            f"Exported At (UTC): {exported_at}",
            f"Exported By: {exported_by}",
            f"Total Messages: {len(messages)}",
            "=" * 72,
            "",
        ]
        if not messages:
            lines.append("(No active messages in this channel.)")
        else:
            for msg in messages:
                tags = []
                if msg["is_ticket_notification"] and msg["ticket_id"]:
                    tags.append(f"Ticket {msg['ticket_id']} | {msg['ticket_priority']} | {msg['ticket_category']}")
                if msg["has_oncall"]:
                    tags.append("@oncall")
                tag_str = f" [{' | '.join(tags)}]" if tags else ""
                lines.append(f"[{msg['created_at']}] {msg['author']}{tag_str}:")
                lines.append(f"  {msg['content']}")
                lines.append("")

        content_bytes = "\n".join(lines).encode("utf-8")
        return (
            content_bytes,
            "text/plain; charset=utf-8",
            f"{channel_id}-history-{date_slug}.txt",
        )

    # =========================================================================
    # TICKETS (8A) & CHANNELS (7A) SHARED TRANSACTIONS
    # =========================================================================
    def _insert_message_tx(
        self,
        conn: sqlite3.Connection,
        channel_id: str,
        author: str,
        content: str,
        created_at: str,
        client_request_id: Optional[str] = None,
        created_by_user_id: Optional[int] = None,
        is_demo: bool = False,
    ) -> Dict[str, Any]:
        if client_request_id:
            existing = conn.execute(
                "SELECT * FROM messages WHERE client_request_id = ?",
                (client_request_id,),
            ).fetchone()
            if existing:
                return self._row_to_message(existing)

        has_oncall = 1 if re.search(r"(?<![a-z0-9_])@oncall(?![a-z0-9_])", content, re.IGNORECASE) else 0
        cursor = conn.execute(
            """
            INSERT INTO messages (
                channel_id, client_request_id, author, content, created_at,
                is_ticket_notification, has_oncall, created_by_user_id, is_demo
            )
            VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                channel_id,
                client_request_id,
                author,
                content,
                created_at,
                has_oncall,
                created_by_user_id,
                1 if is_demo else 0,
            ),
        )
        self._bump_state_version(conn)
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return self._row_to_message(row)

    def _create_ticket_tx(
        self,
        conn: sqlite3.Connection,
        author: str,
        description: str,
        language: str = "en",
        status: str = "Open",
        created_at: Optional[str] = None,
        client_request_id: Optional[str] = None,
        created_by_user_id: Optional[int] = None,
        is_demo: bool = False,
    ) -> Dict[str, Any]:
        if client_request_id:
            existing_ticket = conn.execute(
                "SELECT * FROM tickets WHERE client_request_id = ?",
                (client_request_id,),
            ).fetchone()
            if existing_ticket:
                existing_msg = conn.execute(
                    "SELECT * FROM messages WHERE ticket_id = ?",
                    (existing_ticket["ticket_id"],),
                ).fetchone()
                return {
                    "ticket": self._row_to_ticket(existing_ticket),
                    "message": self._row_to_message(existing_msg) if existing_msg else None,
                    "deduplicated": True,
                }

        triaged = triage_ticket(description, language=language)
        category = triaged["category"]
        priority = triaged["priority"]
        channel_id = triaged["channel_id"]
        clean_lang = triaged["language"]
        timestamp = created_at or utc_now_iso()

        max_seq_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS max_seq FROM tickets").fetchone()
        next_num = 1001 + int(max_seq_row["max_seq"])
        ticket_id = f"INC-{next_num}"

        conn.execute(
            """
            INSERT INTO tickets (
                ticket_id, client_request_id, author, description,
                category, priority, status, channel_id, created_at,
                created_by_user_id, language, is_demo
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticket_id,
                client_request_id,
                author,
                description,
                category,
                priority,
                status,
                channel_id,
                timestamp,
                created_by_user_id,
                clean_lang,
                1 if is_demo else 0,
            ),
        )

        msg_content = format_ticket_message_content(
            ticket_id=ticket_id,
            description=description,
            category=category,
            priority=priority,
            author=author,
            created_at=timestamp,
        )
        has_oncall = 1 if priority == "High" else 0

        msg_cursor = conn.execute(
            """
            INSERT INTO messages (
                channel_id, author, content, created_at,
                is_ticket_notification, ticket_id, ticket_category,
                ticket_priority, ticket_description, has_oncall,
                created_by_user_id, is_demo
            )
            VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                channel_id,
                author,
                msg_content,
                timestamp,
                ticket_id,
                category,
                priority,
                description,
                has_oncall,
                created_by_user_id,
                1 if is_demo else 0,
            ),
        )
        self._bump_state_version(conn)

        ticket_row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        msg_row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_cursor.lastrowid,)).fetchone()

        return {
            "ticket": self._row_to_ticket(ticket_row),
            "message": self._row_to_message(msg_row),
            "deduplicated": False,
        }

    def get_state_version(self) -> int:
        with self._lock, self._connect(write=False) as conn:
            row = conn.execute("SELECT value FROM app_meta WHERE key = 'state_version'").fetchone()
            return int(row["value"]) if row else 1

    def get_health(self) -> Dict[str, Any]:
        with self._lock, self._connect(write=False) as conn:
            schema_row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS ver FROM schema_migrations"
            ).fetchone()
            ticket_count = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            ver_row = conn.execute("SELECT value FROM app_meta WHERE key = 'state_version'").fetchone()
            return {
                "status": "ok",
                "db": "ok",
                "schema_version": int(schema_row["ver"]),
                "state_version": int(ver_row["value"]) if ver_row else 1,
                "tickets": ticket_count,
                "messages": msg_count,
                "users": user_count,
                "retention_days": self.retention_days,
                "uptime_seconds": round(time.monotonic() - self._started_monotonic, 2),
                "time": utc_now_iso(),
            }

    def get_state(self) -> Dict[str, Any]:
        """Return full synchronized state for both Channels (7A) and Triage Queue (8A)."""
        self.purge_expired_messages()
        now_dt = utc_now()
        with self._lock, self._connect(write=False) as conn:
            ver_row = conn.execute("SELECT value FROM app_meta WHERE key = 'state_version'").fetchone()
            state_version = int(ver_row["value"]) if ver_row else 1

            ticket_rows = conn.execute("SELECT * FROM tickets").fetchall()
            tickets = [self._row_to_ticket(r) for r in ticket_rows]
            tickets.sort(key=lambda t: (priority_rank(t["priority"]), -t["seq"]))

            msg_rows = conn.execute(
                "SELECT * FROM messages ORDER BY created_at ASC, id ASC"
            ).fetchall()
            messages_by_channel: Dict[str, List[Dict[str, Any]]] = {
                ch["id"]: [] for ch in CHANNELS
            }
            for r in msg_rows:
                msg = self._row_to_message(r)
                messages_by_channel.setdefault(msg["channel_id"], []).append(msg)

            retention_policy = self._build_retention_policy(messages_by_channel, now_dt)

            return {
                "state_version": state_version,
                "channels": list(CHANNELS),
                "tickets": tickets,
                "messages_by_channel": messages_by_channel,
                "retention_policy": retention_policy,
                "server_time": utc_now_iso(now_dt),
            }

    def create_ticket(
        self,
        description: Any,
        author: Any = "Jordan Lee",
        language: Any = "en",
        client_request_id: Any = None,
        created_by_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        clean_desc = sanitize_text(
            description,
            field_name="Ticket description",
            max_len=MAX_DESCRIPTION_LEN,
            allow_newlines=True,
        )
        raw_author = author if (isinstance(author, str) and author.strip()) else "Jordan Lee"
        clean_author = sanitize_text(
            raw_author,
            field_name="Reporter name",
            max_len=MAX_AUTHOR_LEN,
            allow_newlines=False,
        )
        clean_lang = normalize_language(language)
        req_id = sanitize_request_id(client_request_id)

        with self._lock, self._connect(write=True) as conn:
            result = self._create_ticket_tx(
                conn,
                author=clean_author,
                description=clean_desc,
                language=clean_lang,
                status="Open",
                client_request_id=req_id,
                created_by_user_id=created_by_user_id,
                is_demo=False,
            )
            if not result["deduplicated"] and created_by_user_id is not None:
                t = result["ticket"]
                self._write_audit(
                    conn,
                    actor_user_id=created_by_user_id,
                    action="ticket_created",
                    target=t["ticket_id"],
                    detail=f"{t['priority']} | {t['category']} | lang={t['language']} -> #{t['channel_id']}",
                )
            return result

    def update_ticket_status(
        self,
        ticket_id: str,
        status: Any,
        *,
        actor_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not isinstance(status, str) or status not in VALID_STATUSES:
            raise ValueError(f"Invalid status. Must be one of: {', '.join(VALID_STATUSES)}")
        with self._lock, self._connect(write=True) as conn:
            cur = conn.execute(
                "UPDATE tickets SET status = ? WHERE ticket_id = ?",
                (status, ticket_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Ticket {ticket_id} not found.")
            self._bump_state_version(conn)
            self._write_audit(
                conn,
                actor_user_id=actor_user_id,
                action="ticket_status_updated",
                target=ticket_id,
                detail=f"status={status}",
            )
            row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
            return self._row_to_ticket(row)

    def post_message(
        self,
        channel_id: Any,
        author: Any,
        content: Any,
        client_request_id: Any = None,
        created_by_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not isinstance(channel_id, str) or channel_id not in VALID_CHANNEL_IDS:
            raise ValueError(f"Unknown channel '{channel_id}'.")
        clean_content = sanitize_text(
            content,
            field_name="Message content",
            max_len=MAX_MESSAGE_LEN,
            allow_newlines=True,
        )
        raw_author = author if (isinstance(author, str) and author.strip()) else "Alex Rivera"
        clean_author = sanitize_text(
            raw_author,
            field_name="Sender name",
            max_len=MAX_AUTHOR_LEN,
            allow_newlines=False,
        )
        req_id = sanitize_request_id(client_request_id)

        with self._lock, self._connect(write=True) as conn:
            return self._insert_message_tx(
                conn,
                channel_id=channel_id,
                author=clean_author,
                content=clean_content,
                created_at=utc_now_iso(),
                client_request_id=req_id,
                created_by_user_id=created_by_user_id,
                is_demo=False,
            )
