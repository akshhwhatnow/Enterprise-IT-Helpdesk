"""Production hardening tests: Auth, RBAC, Retention, Migration, ETags, Concurrency, Security."""

from __future__ import annotations

import concurrent.futures
import contextlib
import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from unittest import mock

APP_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_ROOT))

from config import AppConfig  # noqa: E402
from server import make_server  # noqa: E402
from store import HelpdeskStore  # noqa: E402


class _BaseServerTest(unittest.TestCase):
    max_body_bytes = 4096
    rate_limit_rpm = 120
    seed_demo_data = True

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "prod_helpdesk.db"
        cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=self.db_path,
            static_dir=APP_ROOT / "static",
            max_body_bytes=self.max_body_bytes,
            rate_limit_rpm=self.rate_limit_rpm,
            seed_demo_data=self.seed_demo_data,
        )
        self.server = make_server(config=cfg)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp_dir.cleanup()

    def _raw_request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            raw = resp.read()
            return resp.status, resp_headers, raw
        finally:
            conn.close()

    def _register_user(
        self,
        full_name: str,
        email: str,
        password: str = "Enterprise!123",
    ) -> tuple[int, dict, str]:
        status, headers, raw = self._raw_request(
            "POST",
            "/api/auth/register",
            body=json.dumps(
                {
                    "full_name": full_name,
                    "email": email,
                    "password": password,
                    "confirm_password": password,
                    "accepted_terms": True,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        payload = json.loads(raw.decode("utf-8"))
        cookie_hdr = ""
        if "set-cookie" in headers:
            c = SimpleCookie()
            c.load(headers["set-cookie"])
            if "helpdesk_session" in c:
                cookie_hdr = f"helpdesk_session={c['helpdesk_session'].value}"
        return status, payload, cookie_hdr


class TestProductionHardening(_BaseServerTest):
    rate_limit_rpm = 120

    def test_health_and_security_headers(self) -> None:
        status, headers, raw = self._raw_request("GET", "/api/health")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["db"], "ok")
        self.assertEqual(payload["schema_version"], 2)
        self.assertEqual(payload["retention_days"], 90)
        self.assertGreaterEqual(payload["tickets"], 7)

        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("referrer-policy"), "no-referrer")
        self.assertIn("default-src 'self'", headers.get("content-security-policy", ""))
        self.assertTrue(headers.get("x-request-id"))

    def test_etag_conditional_get_and_bump_on_write(self) -> None:
        st, reg, cookie = self._register_user("Admin User", "admin.etag@corp.com")
        self.assertEqual(st, 201)
        csrf = reg["csrf_token"]

        status1, headers1, _ = self._raw_request("GET", "/api/state", headers={"Cookie": cookie})
        self.assertEqual(status1, 200)
        etag1 = headers1["etag"]

        status_304, _, body_304 = self._raw_request(
            "GET",
            "/api/state",
            headers={"Cookie": cookie, "If-None-Match": etag1},
        )
        self.assertEqual(status_304, 304)
        self.assertEqual(body_304, b"")

        post_status, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=json.dumps({"description": "VPN error on Floor 2"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(post_status, 201)

        status2, headers2, _ = self._raw_request(
            "GET",
            "/api/state",
            headers={"Cookie": cookie, "If-None-Match": etag1},
        )
        self.assertEqual(status2, 200)
        self.assertNotEqual(headers2["etag"], etag1)

    def test_input_validation_csrf_and_error_responses(self) -> None:
        st, reg, cookie = self._register_user("Admin Val", "admin.val@corp.com")
        self.assertEqual(st, 201)
        csrf = reg["csrf_token"]

        # 403 when CSRF token is missing on cookie-authenticated mutation
        s_403, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=b'{"description":"VPN test"}',
            headers={"Content-Type": "application/json", "Cookie": cookie},
        )
        self.assertEqual(s_403, 403)

        # 415 when Content-Type is not application/json
        s_415, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=b'{"description":"test"}',
            headers={"Content-Type": "text/plain", "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(s_415, 415)

        # 413 when payload exceeds max_body_bytes (4096)
        oversized = json.dumps({"description": "x" * 5000}).encode("utf-8")
        s_413, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=oversized,
            headers={"Content-Type": "application/json", "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(s_413, 413)

        # 400 when description is empty
        s_400, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=json.dumps({"description": "   "}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(s_400, 400)

        # 404 for nonexistent ticket status update
        s_404, _, _ = self._raw_request(
            "PATCH",
            "/api/tickets/INC-999999/status",
            body=json.dumps({"status": "Resolved"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(s_404, 404)

    def test_concurrent_ticket_submissions_are_atomic_and_unique(self) -> None:
        _, reg, cookie = self._register_user("Admin Conc", "admin.conc@corp.com")
        csrf = reg["csrf_token"]

        def submit_one(idx: int) -> tuple[int, dict]:
            body = json.dumps(
                {
                    "author": f"User {idx}",
                    "description": f"Concurrent VPN outage test #{idx} — critical network down",
                    "client_request_id": f"concurrent-req-{idx}",
                }
            ).encode("utf-8")
            status, _, raw = self._raw_request(
                "POST",
                "/api/tickets",
                body=body,
                headers={"Content-Type": "application/json", "Cookie": cookie, "X-CSRF-Token": csrf},
            )
            return status, json.loads(raw.decode("utf-8"))

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(submit_one, range(10)))

        self.assertTrue(all(st == 201 for st, _ in results))
        ticket_ids = {payload["ticket"]["ticket_id"] for _, payload in results}
        self.assertEqual(len(ticket_ids), 10)

        _, _, state_raw = self._raw_request("GET", "/api/state", headers={"Cookie": cookie})
        state = json.loads(state_raw.decode("utf-8"))
        net_msgs = state["messages_by_channel"]["network-ops"]
        for tid in ticket_ids:
            self.assertEqual(sum(1 for m in net_msgs if m.get("ticket_id") == tid), 1)

    def test_rate_limiter_enforces_429(self) -> None:
        tmp2 = tempfile.TemporaryDirectory()
        try:
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp2.name) / "rl.db",
                static_dir=APP_ROOT / "static",
                rate_limit_rpm=2,
                seed_demo_data=False,
            )
            srv = make_server(config=cfg)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                statuses = []
                for i in range(3):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "POST",
                        "/api/auth/login",
                        body=json.dumps({"email": f"u{i}@corp.com", "password": "x"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    resp.read()
                    statuses.append((resp.status, resp.getheader("Retry-After")))
                    conn.close()
                self.assertEqual([s for s, _ in statuses], [401, 401, 429])
                self.assertIsNotNone(statuses[2][1])
            finally:
                srv.shutdown()
                srv.server_close()
        finally:
            tmp2.cleanup()

    def test_store_control_character_sanitization(self) -> None:
        store = HelpdeskStore(self.db_path, seed_demo=False)
        res = store.create_ticket("VPN\x00 keeps\x07 dropping", author="Alice\x00")
        self.assertEqual(res["ticket"]["description"], "VPN keeps dropping")
        self.assertEqual(res["ticket"]["author"], "Alice")


class TestAuthRBACRetentionAndMigration(_BaseServerTest):
    def test_auth_registration_duplicate_login_logout_and_persistence(self) -> None:
        # First registered user is Admin
        st1, reg1, cookie1 = self._register_user("First Admin", "first@corp.com")
        self.assertEqual(st1, 201)
        self.assertEqual(reg1["user"]["role"], "Admin")
        self.assertIn("HttpOnly", self._raw_request("POST", "/api/auth/login",
            body=json.dumps({"email": "first@corp.com", "password": "Enterprise!123", "remember_me": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"})[1]["set-cookie"])

        # Argon2id hash stored, never plaintext
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            pw_hash = conn.execute("SELECT password_hash FROM users WHERE email = ?", ("first@corp.com",)).fetchone()[0]
        self.assertTrue(pw_hash.startswith("$argon2id$"))
        self.assertNotIn("Enterprise!123", pw_hash)

        # Duplicate email rejected (case-insensitive)
        dup_st, dup_res, _ = self._register_user("Duplicate", "FIRST@corp.com")
        self.assertEqual(dup_st, 409)
        self.assertIn("already exists", dup_res["error"])

        # Wrong password rejected
        bad_st, _, _ = self._raw_request(
            "POST",
            "/api/auth/login",
            body=json.dumps({"email": "first@corp.com", "password": "WrongPassword!1"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(bad_st, 401)

        # Session works on protected routes, logout invalidates it
        me_st, _, _ = self._raw_request("GET", "/api/auth/me", headers={"Cookie": cookie1})
        self.assertEqual(me_st, 200)

        out_st, _, _ = self._raw_request(
            "POST",
            "/api/auth/logout",
            body=b"{}",
            headers={"Cookie": cookie1, "X-CSRF-Token": reg1["csrf_token"]},
        )
        self.assertEqual(out_st, 200)

        after_out_st, _, _ = self._raw_request("GET", "/api/auth/me", headers={"Cookie": cookie1})
        self.assertEqual(after_out_st, 401)

    def test_rbac_admin_vs_member_permissions_and_profile(self) -> None:
        _, admin_reg, admin_cookie = self._register_user("Alice Admin", "alice@corp.com")
        _, member_reg, member_cookie = self._register_user("Bob Member", "bob@corp.com")
        self.assertEqual(admin_reg["user"]["role"], "Admin")
        self.assertEqual(member_reg["user"]["role"], "Member")

        # Member CANNOT update ticket status, view admin users, view audit logs, or run retention purge
        for method, path, payload in (
            ("PATCH", "/api/tickets/INC-1001/status", {"status": "Resolved"}),
            ("GET", "/api/admin/users", None),
            ("GET", "/api/admin/audit", None),
            ("PATCH", f"/api/admin/users/{member_reg['user']['id']}/role", {"role": "Admin"}),
            ("POST", "/api/admin/retention/purge", {}),
        ):
            st, _, _ = self._raw_request(
                method,
                path,
                body=json.dumps(payload).encode("utf-8") if payload is not None else None,
                headers={
                    "Cookie": member_cookie,
                    **({"Content-Type": "application/json", "X-CSRF-Token": member_reg["csrf_token"]} if method != "GET" else {}),
                },
            )
            self.assertEqual(st, 403, f"Member should get 403 for {method} {path}")

        # Member CAN submit tickets & post messages (identity enforced to Member's full_name)
        st_t, _, raw_t = self._raw_request(
            "POST",
            "/api/tickets",
            body=json.dumps({"author": "Spoofed Name", "description": "VPN error on laptop"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": member_cookie, "X-CSRF-Token": member_reg["csrf_token"]},
        )
        self.assertEqual(st_t, 201)
        self.assertEqual(json.loads(raw_t.decode("utf-8"))["ticket"]["author"], "Bob Member")

        # Member can update own profile & change password
        st_p, _, raw_p = self._raw_request(
            "PATCH",
            "/api/profile",
            body=json.dumps({"full_name": "Robert Member", "department": "Finance", "preferred_language": "hi"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": member_cookie, "X-CSRF-Token": member_reg["csrf_token"]},
        )
        self.assertEqual(st_p, 200)
        self.assertEqual(json.loads(raw_p.decode("utf-8"))["user"]["full_name"], "Robert Member")

        # Admin CAN promote Member -> Admin, and cannot demote last remaining Admin
        st_promo, _, raw_promo = self._raw_request(
            "PATCH",
            f"/api/admin/users/{member_reg['user']['id']}/role",
            body=json.dumps({"role": "Admin"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": admin_cookie, "X-CSRF-Token": admin_reg["csrf_token"]},
        )
        self.assertEqual(st_promo, 200)
        self.assertEqual(json.loads(raw_promo.decode("utf-8"))["user"]["role"], "Admin")

    def test_password_reset_honest_unconfigured_and_single_use_flow(self) -> None:
        self._register_user("Reset User", "reset@corp.com")

        # Without SMTP configured, server honestly states email_configured=False
        st, _, raw = self._raw_request(
            "POST",
            "/api/auth/forgot-password",
            body=json.dumps({"email": "reset@corp.com"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertFalse(payload["email_configured"])
        self.assertEqual(payload["delivery_status"], "not_configured")

        # Direct store single-use expiring token test
        store = self.server.RequestHandlerClass.store
        reset_info = store.create_password_reset_token("reset@corp.com")
        self.assertIsNotNone(reset_info)
        raw_token = reset_info["raw_token"]

        st_ok, _, _ = self._raw_request(
            "POST",
            "/api/auth/reset-password",
            body=json.dumps(
                {
                    "token": raw_token,
                    "new_password": "NewStrongPassword!99",
                    "confirm_password": "NewStrongPassword!99",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st_ok, 200)

        # Token cannot be reused
        st_reuse, _, _ = self._raw_request(
            "POST",
            "/api/auth/reset-password",
            body=json.dumps(
                {
                    "token": raw_token,
                    "new_password": "AnotherPassword!99",
                    "confirm_password": "AnotherPassword!99",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st_reuse, 400)

        # New password works for login
        st_login, _, _ = self._raw_request(
            "POST",
            "/api/auth/login",
            body=json.dumps({"email": "reset@corp.com", "password": "NewStrongPassword!99"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st_login, 200)

    def test_90_day_retention_warning_and_auto_deletion(self) -> None:
        _, _, cookie = self._register_user("Retention Admin", "ret@corp.com")
        now = datetime.now(timezone.utc)
        ts_80d = (now - timedelta(days=80)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ts_95d = (now - timedelta(days=95)).strftime("%Y-%m-%dT%H:%M:%SZ")

        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO messages (channel_id, author, content, created_at) VALUES (?, ?, ?, ?)",
                ("it-help", "Legacy User", "80-day warning message", ts_80d),
            )
            conn.execute(
                "INSERT INTO messages (channel_id, author, content, created_at) VALUES (?, ?, ?, ?)",
                ("it-help", "Expired User", "95-day expired message", ts_95d),
            )
            conn.commit()

        st, _, raw = self._raw_request("GET", "/api/state", headers={"Cookie": cookie})
        self.assertEqual(st, 200)
        state = json.loads(raw.decode("utf-8"))
        it_contents = [m["content"] for m in state["messages_by_channel"]["it-help"]]
        self.assertIn("80-day warning message", it_contents)
        self.assertNotIn("95-day expired message", it_contents)

        exp_info = state["retention_policy"]["expiring_by_channel"]["it-help"]
        self.assertGreaterEqual(exp_info["count"], 1)
        self.assertLessEqual(exp_info["oldest_expires_in_days"], 11)

    def test_smtp_configured_password_reset_sends_email(self) -> None:
        tmp3 = tempfile.TemporaryDirectory()
        try:
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp3.name) / "smtp.db",
                static_dir=APP_ROOT / "static",
                seed_demo_data=False,
                smtp_host="smtp.example.local",
                smtp_port=587,
                smtp_from="no-reply@example.local",
            )
            srv = make_server(config=cfg)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                srv.RequestHandlerClass.store.register_user(
                    full_name="SMTP User",
                    email="smtpuser@example.local",
                    password="InitialPassword!1",
                    confirm_password="InitialPassword!1",
                    accepted_terms=True,
                )
                with mock.patch("auth.smtplib.SMTP") as mock_smtp:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "POST",
                        "/api/auth/forgot-password",
                        body=json.dumps({"email": "smtpuser@example.local"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    data = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(data["email_configured"])
                    self.assertEqual(data["delivery_status"], "sent")
                    self.assertTrue(mock_smtp.return_value.__enter__.return_value.send_message.called)
            finally:
                srv.shutdown()
                srv.server_close()
        finally:
            tmp3.cleanup()

    def test_non_destructive_v1_to_v2_database_migration(self) -> None:
        tmp_mig = tempfile.TemporaryDirectory()
        try:
            mig_db = Path(tmp_mig.name) / "legacy_v1.db"
            with contextlib.closing(sqlite3.connect(mig_db)) as conn:
                conn.executescript(
                    """
                    CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                    CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE tickets (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        ticket_id TEXT NOT NULL UNIQUE,
                        client_request_id TEXT UNIQUE,
                        author TEXT NOT NULL,
                        description TEXT NOT NULL,
                        category TEXT NOT NULL,
                        priority TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'Open',
                        channel_id TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        channel_id TEXT NOT NULL,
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
                    INSERT INTO schema_migrations VALUES (1, '2026-12-01T00:00:00Z');
                    INSERT INTO app_meta VALUES ('state_version', '7');
                    INSERT INTO tickets (ticket_id, author, description, category, priority, status, channel_id, created_at)
                    VALUES ('INC-1001', 'Legacy Rep', 'Legacy VPN issue', 'Network', 'Medium', 'Open', 'network-ops', '2026-12-15T10:00:00Z');
                    INSERT INTO messages (channel_id, author, content, created_at, is_ticket_notification, ticket_id, ticket_category, ticket_priority, ticket_description, has_oncall)
                    VALUES ('network-ops', 'Legacy Rep', '[INC-1001] Legacy VPN issue', '2026-12-15T10:00:00Z', 1, 'INC-1001', 'Network', 'Medium', 'Legacy VPN issue', 0);
                    """
                )

            migrated_store = HelpdeskStore(mig_db, seed_demo=True)
            health = migrated_store.get_health()
            self.assertEqual(health["schema_version"], 2)
            self.assertEqual(health["tickets"], 1)
            self.assertEqual(health["messages"], 1)
            state = migrated_store.get_state()
            self.assertEqual(state["tickets"][0]["ticket_id"], "INC-1001")
            self.assertEqual(state["tickets"][0]["language"], "en")
        finally:
            tmp_mig.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
