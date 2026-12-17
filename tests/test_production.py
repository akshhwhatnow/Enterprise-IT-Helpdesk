"""Production hardening tests: concurrency, ETags, security headers, rate limits, validation."""

from __future__ import annotations

import concurrent.futures
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_ROOT))

from config import AppConfig  # noqa: E402
from server import make_server  # noqa: E402
from store import HelpdeskStore  # noqa: E402


class TestProductionHardening(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "prod_helpdesk.db"
        cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=self.db_path,
            static_dir=APP_ROOT / "static",
            max_body_bytes=4096,
            rate_limit_rpm=50,
            seed_demo_data=True,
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

    def test_health_and_security_headers(self) -> None:
        status, headers, raw = self._raw_request("GET", "/api/health")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["db"], "ok")
        self.assertEqual(payload["schema_version"], 1)
        self.assertGreaterEqual(payload["tickets"], 7)

        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("referrer-policy"), "no-referrer")
        self.assertIn("default-src 'self'", headers.get("content-security-policy", ""))
        self.assertTrue(headers.get("x-request-id"))

    def test_etag_conditional_get_and_bump_on_write(self) -> None:
        status1, headers1, _ = self._raw_request("GET", "/api/state")
        self.assertEqual(status1, 200)
        etag1 = headers1["etag"]

        status_304, _, body_304 = self._raw_request(
            "GET",
            "/api/state",
            headers={"If-None-Match": etag1},
        )
        self.assertEqual(status_304, 304)
        self.assertEqual(body_304, b"")

        # Write ticket -> ETag changes
        post_status, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=json.dumps({"author": "Sam", "description": "VPN error on Floor 2"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(post_status, 201)

        status2, headers2, _ = self._raw_request(
            "GET",
            "/api/state",
            headers={"If-None-Match": etag1},
        )
        self.assertEqual(status2, 200)
        self.assertNotEqual(headers2["etag"], etag1)

    def test_input_validation_and_error_responses(self) -> None:
        # 415 when Content-Type is not application/json
        s_415, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=b'{"description":"test"}',
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(s_415, 415)

        # 413 when payload exceeds max_body_bytes (4096)
        oversized = json.dumps({"description": "x" * 5000}).encode("utf-8")
        s_413, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=oversized,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(s_413, 413)

        # 400 when description is empty
        s_400, _, _ = self._raw_request(
            "POST",
            "/api/tickets",
            body=json.dumps({"description": "   "}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(s_400, 400)

        # 404 for nonexistent ticket status update
        s_404, _, _ = self._raw_request(
            "PATCH",
            "/api/tickets/INC-999999/status",
            body=json.dumps({"status": "Resolved"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(s_404, 404)

    def test_concurrent_ticket_submissions_are_atomic_and_unique(self) -> None:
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
                headers={"Content-Type": "application/json"},
            )
            return status, json.loads(raw.decode("utf-8"))

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(submit_one, range(10)))

        self.assertTrue(all(st == 201 for st, _ in results))
        ticket_ids = {payload["ticket"]["ticket_id"] for _, payload in results}
        self.assertEqual(len(ticket_ids), 10)

        _, _, state_raw = self._raw_request("GET", "/api/state")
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
                        "/api/tickets",
                        body=json.dumps({"description": f"Ticket {i} VPN issue"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    resp.read()
                    statuses.append((resp.status, resp.getheader("Retry-After")))
                    conn.close()
                self.assertEqual([s for s, _ in statuses], [201, 201, 429])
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
