"""Integration & unit tests covering all 16 Enterprise IT Helpdesk requirements."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_ROOT))

from server import make_server  # noqa: E402
from store import HelpdeskStore  # noqa: E402
from triage import CHANNELS, assign_priority, classify_category, resolve_channel  # noqa: E402


class TestDeterministicTriage(unittest.TestCase):
    def test_all_five_categories(self) -> None:
        self.assertEqual(classify_category("My account locked after password reset"), "Password")
        self.assertEqual(classify_category("VPN keeps dropping on Floor 3."), "Network")
        self.assertEqual(classify_category("Excel application keeps crashing with error"), "Software")
        self.assertEqual(classify_category("Duplicate charge on our subscription invoice"), "Billing")
        self.assertEqual(classify_category("Need a replacement desk chair for Room 4"), "Other")

    def test_all_three_priorities(self) -> None:
        self.assertEqual(
            assign_priority("Entire network down across HQ — critical outage affecting all users"),
            "High",
        )
        self.assertEqual(
            assign_priority("VPN keeps dropping intermittently on Floor 3"),
            "Medium",
        )
        self.assertEqual(
            assign_priority("Question about updating my Slack profile photo"),
            "Low",
        )

    def test_channel_mapping(self) -> None:
        self.assertEqual(resolve_channel("Network"), "network-ops")
        self.assertEqual(resolve_channel("Password"), "access-password")
        self.assertEqual(resolve_channel("Billing"), "billing-software")
        self.assertEqual(resolve_channel("Software"), "billing-software")
        self.assertEqual(resolve_channel("Other"), "it-help")


class TestSharedStoreAndHTTPIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_helpdesk.db"
        self.server = make_server(host="127.0.0.1", port=0, db_path=self.db_path)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp_dir.cleanup()

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            payload = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"Content-Type": "application/json"} if body is not None else {}
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
        finally:
            conn.close()

    def test_seeded_data_completeness_and_consistency(self) -> None:
        status, state = self._request("GET", "/api/state")
        self.assertEqual(status, 200)

        channels = state["channels"]
        self.assertEqual([c["id"] for c in channels], [c["id"] for c in CHANNELS])

        tickets = state["tickets"]
        categories = {t["category"] for t in tickets}
        priorities = {t["priority"] for t in tickets}
        self.assertEqual(categories, {"Password", "Network", "Software", "Billing", "Other"})
        self.assertEqual(priorities, {"High", "Medium", "Low"})

        # At least one High-priority network outage
        self.assertTrue(
            any(t["priority"] == "High" and t["category"] == "Network" for t in tickets)
        )

        # Strict High -> Medium -> Low sort verification
        rank = {"High": 0, "Medium": 1, "Low": 2}
        ranks = [rank[t["priority"]] for t in tickets]
        self.assertEqual(ranks, sorted(ranks))

        # Every seeded ticket has exactly one matching channel notification
        all_msgs = [
            msg
            for msg_list in state["messages_by_channel"].values()
            for msg in msg_list
        ]
        for ticket in tickets:
            matching = [m for m in all_msgs if m.get("ticket_id") == ticket["ticket_id"]]
            self.assertEqual(len(matching), 1)
            msg = matching[0]
            self.assertEqual(msg["channel_id"], ticket["channel_id"])
            self.assertEqual(msg["author"], ticket["author"])
            self.assertIn(ticket["ticket_id"], msg["content"])
            self.assertIn(ticket["description"], msg["content"])
            if ticket["priority"] == "High":
                self.assertIn("@oncall", msg["content"])
                self.assertTrue(msg["has_oncall"])

    def test_ticket_submission_creates_sorted_ticket_and_channel_message_atomically(self) -> None:
        status, res = self._request(
            "POST",
            "/api/tickets",
            {
                "author": "Taylor Brooks",
                "description": "Critical outage: entire network down on Floor 5 Wi-Fi and VPN",
                "client_request_id": "req-unique-1",
            },
        )
        self.assertEqual(status, 201)
        ticket = res["ticket"]
        msg = res["message"]
        self.assertEqual(ticket["category"], "Network")
        self.assertEqual(ticket["priority"], "High")
        self.assertEqual(ticket["channel_id"], "network-ops")
        self.assertEqual(msg["channel_id"], "network-ops")
        self.assertIn("@oncall", msg["content"])
        self.assertIn(ticket["ticket_id"], msg["content"])
        self.assertIn(ticket["author"], msg["content"])

        # Duplicate client_request_id must not create a second ticket or message
        dup_status, dup_res = self._request(
            "POST",
            "/api/tickets",
            {
                "author": "Taylor Brooks",
                "description": "Critical outage: entire network down on Floor 5 Wi-Fi and VPN",
                "client_request_id": "req-unique-1",
            },
        )
        self.assertEqual(dup_status, 200)
        self.assertTrue(dup_res["deduplicated"])
        self.assertEqual(dup_res["ticket"]["ticket_id"], ticket["ticket_id"])

        # Verify shared state has exactly one entry and remains strictly sorted
        _, state = self._request("GET", "/api/state")
        matched_tickets = [t for t in state["tickets"] if t["ticket_id"] == ticket["ticket_id"]]
        self.assertEqual(len(matched_tickets), 1)
        self.assertEqual(state["tickets"][0]["ticket_id"], ticket["ticket_id"])

        net_msgs = [
            m for m in state["messages_by_channel"]["network-ops"]
            if m.get("ticket_id") == ticket["ticket_id"]
        ]
        self.assertEqual(len(net_msgs), 1)

    def test_channel_message_and_status_persistence(self) -> None:
        status, msg_res = self._request(
            "POST",
            "/api/messages",
            {
                "channel_id": "it-help",
                "author": "Jordan Lee",
                "content": "Checking in with @alex and @oncall for printer access.",
                "client_request_id": "msg-unique-1",
            },
        )
        self.assertEqual(status, 201)
        self.assertTrue(msg_res["message"]["has_oncall"])

        # Re-open store from disk to confirm persistence
        reloaded_store = HelpdeskStore(db_path=self.db_path)
        reloaded_state = reloaded_store.get_state()
        it_msgs = reloaded_state["messages_by_channel"]["it-help"]
        self.assertTrue(any("printer access" in m["content"] for m in it_msgs))

        # Verify status update persists in shared store
        patch_status, patch_res = self._request(
            "PATCH",
            "/api/tickets/INC-1001/status",
            {"status": "Resolved"},
        )
        self.assertEqual(patch_status, 200)
        self.assertEqual(patch_res["ticket"]["status"], "Resolved")

    def test_all_categories_and_priorities_route_and_sort_via_http(self) -> None:
        cases = [
            ("User A", "System-wide failure: authentication login gateway completely down", "Password", "High", "access-password"),
            ("User B", "Payment failed repeatedly on software subscription invoice", "Billing", "Medium", "billing-software"),
            ("User C", "Desktop application keeps crashing with an error on launch", "Software", "Medium", "billing-software"),
            ("User D", "Question about requesting a monitor arm for Desk 9", "Other", "Low", "it-help"),
        ]
        created_ids = []
        for author, desc, expected_cat, expected_prio, expected_ch in cases:
            status, res = self._request("POST", "/api/tickets", {"author": author, "description": desc})
            self.assertEqual(status, 201)
            t = res["ticket"]
            m = res["message"]
            created_ids.append(t["ticket_id"])
            self.assertEqual(t["category"], expected_cat)
            self.assertEqual(t["priority"], expected_prio)
            self.assertEqual(t["channel_id"], expected_ch)
            self.assertEqual(m["channel_id"], expected_ch)
            if expected_prio == "High":
                self.assertIn("@oncall", m["content"])
                self.assertTrue(m["has_oncall"])
            else:
                self.assertNotIn("@oncall", m["content"])
                self.assertFalse(m["has_oncall"])

        _, state = self._request("GET", "/api/state")
        rank = {"High": 0, "Medium": 1, "Low": 2}
        ranks = [rank[t["priority"]] for t in state["tickets"]]
        self.assertEqual(ranks, sorted(ranks))
        for tid in created_ids:
            self.assertTrue(any(t["ticket_id"] == tid for t in state["tickets"]))

    def test_static_frontend_served(self) -> None:
        for asset in ("/", "/styles.css", "/app.js"):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                conn.request("GET", asset)
                resp = conn.getresponse()
                body = resp.read()
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(body), 100)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
