"""Production SQLite shared data store for Products 7A and 8A."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from triage import CHANNELS, priority_rank, triage_ticket

VALID_CHANNEL_IDS = {ch["id"] for ch in CHANNELS}
VALID_STATUSES = ("Open", "In Progress", "Resolved")

MAX_AUTHOR_LEN = 60
MAX_DESCRIPTION_LEN = 2000
MAX_MESSAGE_LEN = 2000
MAX_REQUEST_ID_LEN = 128

SCHEMA_VERSION = 1

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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

    def __init__(self, db_path: Path | str, *, seed_demo: bool = True) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._started_monotonic = time.monotonic()
        self._init_db()
        if seed_demo:
            self._seed_if_empty()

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
                conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, utc_now_iso()),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO app_meta (key, value) VALUES ('state_version', '1')"
                )
            finally:
                conn.close()

    def _bump_state_version(self, conn: sqlite3.Connection) -> int:
        conn.execute(
            "UPDATE app_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'state_version'"
        )
        row = conn.execute("SELECT value FROM app_meta WHERE key = 'state_version'").fetchone()
        return int(row["value"]) if row else 1

    def _seed_if_empty(self) -> None:
        with self._lock, self._connect(write=True) as conn:
            ticket_count = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            if ticket_count > 0 or msg_count > 0:
                return

            now = datetime.now(timezone.utc)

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
                self._insert_message_tx(conn, channel_id, author, content, created_at)

            seeded_tickets = [
                {
                    "author": "Marcus Vance",
                    "description": "Core router failure causing entire network down across Building A — critical outage affecting all users.",
                    "status": "In Progress",
                    "created_at": ts(95),
                },
                {
                    "author": "Elena Rostova",
                    "description": "Urgent security incident: SSO authentication gateway returning 500 errors and executive accounts locked.",
                    "status": "Open",
                    "created_at": ts(75),
                },
                {
                    "author": "Priya Nair",
                    "description": "VPN keeps dropping on Floor 3 every 15 minutes during client video calls.",
                    "status": "Open",
                    "created_at": ts(60),
                },
                {
                    "author": "Devon Brooks",
                    "description": "Desktop Salesforce plugin application keeps crashing with an error after today's update.",
                    "status": "In Progress",
                    "created_at": ts(48),
                },
                {
                    "author": "Hannah Kim",
                    "description": "Duplicate charge on our Q4 cloud analytics subscription invoice — vendor payment failed.",
                    "status": "Open",
                    "created_at": ts(35),
                },
                {
                    "author": "Liam O'Connor",
                    "description": "How do I reset my MFA recovery password codes before switching to a new phone?",
                    "status": "Open",
                    "created_at": ts(22),
                },
                {
                    "author": "Chloe Bennett",
                    "description": "Request for a spare USB-C docking station and HDMI cable for Conference Room 4B.",
                    "status": "Open",
                    "created_at": ts(12),
                },
            ]
            for item in seeded_tickets:
                self._create_ticket_tx(
                    conn,
                    author=item["author"],
                    description=item["description"],
                    status=item["status"],
                    created_at=item["created_at"],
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
                self._insert_message_tx(conn, channel_id, author, content, created_at)

    def _insert_message_tx(
        self,
        conn: sqlite3.Connection,
        channel_id: str,
        author: str,
        content: str,
        created_at: str,
        client_request_id: Optional[str] = None,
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
                is_ticket_notification, has_oncall
            )
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (channel_id, client_request_id, author, content, created_at, has_oncall),
        )
        self._bump_state_version(conn)
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return self._row_to_message(row)

    def _create_ticket_tx(
        self,
        conn: sqlite3.Connection,
        author: str,
        description: str,
        status: str = "Open",
        created_at: Optional[str] = None,
        client_request_id: Optional[str] = None,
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

        triaged = triage_ticket(description)
        category = triaged["category"]
        priority = triaged["priority"]
        channel_id = triaged["channel_id"]
        timestamp = created_at or utc_now_iso()

        max_seq_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS max_seq FROM tickets").fetchone()
        next_num = 1001 + int(max_seq_row["max_seq"])
        ticket_id = f"INC-{next_num}"

        conn.execute(
            """
            INSERT INTO tickets (
                ticket_id, client_request_id, author, description,
                category, priority, status, channel_id, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                ticket_priority, ticket_description, has_oncall
            )
            VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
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
            ver_row = conn.execute("SELECT value FROM app_meta WHERE key = 'state_version'").fetchone()
            return {
                "status": "ok",
                "db": "ok",
                "schema_version": int(schema_row["ver"]),
                "state_version": int(ver_row["value"]) if ver_row else 1,
                "tickets": ticket_count,
                "messages": msg_count,
                "uptime_seconds": round(time.monotonic() - self._started_monotonic, 2),
                "time": utc_now_iso(),
            }

    def get_state(self) -> Dict[str, Any]:
        """Return full synchronized state for both Channels (7A) and Triage Queue (8A)."""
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

            return {
                "state_version": state_version,
                "channels": list(CHANNELS),
                "tickets": tickets,
                "messages_by_channel": messages_by_channel,
                "server_time": utc_now_iso(),
            }

    def create_ticket(
        self,
        description: Any,
        author: Any = "Jordan Lee",
        client_request_id: Any = None,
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
        req_id = sanitize_request_id(client_request_id)

        with self._lock, self._connect(write=True) as conn:
            return self._create_ticket_tx(
                conn,
                author=clean_author,
                description=clean_desc,
                status="Open",
                client_request_id=req_id,
            )

    def update_ticket_status(self, ticket_id: str, status: Any) -> Dict[str, Any]:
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
            row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
            return self._row_to_ticket(row)

    def post_message(
        self,
        channel_id: Any,
        author: Any,
        content: Any,
        client_request_id: Any = None,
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
            )
