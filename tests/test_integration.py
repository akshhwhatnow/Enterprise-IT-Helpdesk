"""Integration & unit tests covering 7A + 8A, multilingual triage, exports, and auth protection."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.cookies import SimpleCookie
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_ROOT))

from server import make_server  # noqa: E402
from store import HelpdeskStore  # noqa: E402
from triage import CHANNELS, assign_priority, classify_category, resolve_channel, triage_ticket  # noqa: E402


class TestDeterministicTriage(unittest.TestCase):
    def test_all_five_categories_english(self) -> None:
        self.assertEqual(classify_category("My account locked after password reset"), "Password")
        self.assertEqual(classify_category("VPN keeps dropping on Floor 3."), "Network")
        self.assertEqual(classify_category("Excel application keeps crashing with error"), "Software")
        self.assertEqual(classify_category("Duplicate charge on our subscription invoice"), "Billing")
        self.assertEqual(classify_category("Need a replacement desk chair for Room 4"), "Other")

    def test_all_three_priorities_english(self) -> None:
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

    def test_multilingual_hindi_triage(self) -> None:
        res_pw = triage_ticket("मेरा पासवर्ड रीसेट करें, खाता लॉक हो गया है", "hi")
        self.assertEqual(res_pw["category"], "Password")
        self.assertEqual(res_pw["priority"], "Medium")
        self.assertEqual(res_pw["channel_id"], "access-password")

        res_net = triage_ticket("पूरा नेटवर्क बंद है, गंभीर आउटेज सभी उपयोगकर्ता प्रभावित", "hi")
        self.assertEqual(res_net["category"], "Network")
        self.assertEqual(res_net["priority"], "High")
        self.assertEqual(res_net["channel_id"], "network-ops")

        res_bill = triage_ticket("हमारी सदस्यता के चालान पर दोहरा शुल्क लगा है", "hi")
        self.assertEqual(res_bill["category"], "Billing")
        self.assertEqual(res_bill["priority"], "Medium")
        self.assertEqual(res_bill["channel_id"], "billing-software")

        res_sw = triage_ticket("डेस्कटॉप एप्लिकेशन अपडेट के बाद जानकारी के बिना बंद हो रहा है और सॉफ्टवेयर बग है", "hi")
        self.assertEqual(res_sw["category"], "Software")
        self.assertEqual(res_sw["channel_id"], "billing-software")

    def test_multilingual_kannada_triage(self) -> None:
        res_pw = triage_ticket("ನನ್ನ ಪಾಸ್‌ವರ್ಡ್ ಮರೆತಿದ್ದೇನೆ ಮತ್ತು ಖಾತೆ ಲಾಕ್ ಆಗಿದೆ", "kn")
        self.assertEqual(res_pw["category"], "Password")
        self.assertEqual(res_pw["priority"], "Medium")
        self.assertEqual(res_pw["channel_id"], "access-password")

        res_net = triage_ticket("ಇಡೀ ನೆಟ್‌ವರ್ಕ್ ಸ್ಥಗಿತಗೊಂಡಿದೆ ತುರ್ತು ಸಹಾಯ ಬೇಕು", "kn")
        self.assertEqual(res_net["category"], "Network")
        self.assertEqual(res_net["priority"], "High")
        self.assertEqual(res_net["channel_id"], "network-ops")

        res_bill = triage_ticket("ಇನ್‌ವಾಯ್ಸ್ ಪಾವತಿ ವಿಫಲವಾಗಿದೆ ಎರಡು ಬಾರಿ ಶುಲ್ಕ", "kn")
        self.assertEqual(res_bill["category"], "Billing")
        self.assertEqual(res_bill["priority"], "Medium")
        self.assertEqual(res_bill["channel_id"], "billing-software")

        res_sw = triage_ticket("ಸಾಫ್ಟ್‌ವೇರ್ ಅಪ್ಲಿಕೇಶನ್ ಹೊಸ ಅಪ್‌ಡೇಟ್ ಕುರಿತು ಮಾಹಿತಿ ಬೇಕು", "kn")
        self.assertEqual(res_sw["category"], "Software")
        self.assertEqual(res_sw["priority"], "Low")
        self.assertEqual(res_sw["channel_id"], "billing-software")

    def test_multilingual_urdu_triage(self) -> None:
        res_pw = triage_ticket("میرا پاس ورڈ ری سیٹ کریں اکاؤنٹ لاک ہو گیا ہے", "ur")
        self.assertEqual(res_pw["category"], "Password")
        self.assertEqual(res_pw["priority"], "Medium")
        self.assertEqual(res_pw["channel_id"], "access-password")

        res_net = triage_ticket("پورا نیٹ ورک بند ہے فوری ہنگامی صورتحال", "ur")
        self.assertEqual(res_net["category"], "Network")
        self.assertEqual(res_net["priority"], "High")
        self.assertEqual(res_net["channel_id"], "network-ops")

        res_bill = triage_ticket("انوائس پر دوہرا چارج آ گیا ہے ادائیگی ناکام", "ur")
        self.assertEqual(res_bill["category"], "Billing")
        self.assertEqual(res_bill["priority"], "Medium")
        self.assertEqual(res_bill["channel_id"], "billing-software")

        res_sw = triage_ticket("ایپ کریش ہو رہی ہے اور سافٹ ویئر میں خرابی ہے", "ur")
        self.assertEqual(res_sw["category"], "Software")
        self.assertEqual(res_sw["priority"], "Medium")
        self.assertEqual(res_sw["channel_id"], "billing-software")

    def test_unsupported_language_rejected(self) -> None:
        with self.assertRaises(ValueError):
            triage_ticket("Test issue", "fr")


class TestSharedStoreAndHTTPIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_helpdesk.db"
        self.server = make_server(host="127.0.0.1", port=0, db_path=self.db_path)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = ""
        self.csrf_token = ""
        self._register_admin()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp_dir.cleanup()

    def _raw_request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        authenticated: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            payload = json.dumps(body).encode("utf-8") if body is not None else None
            headers: dict[str, str] = {}
            if body is not None:
                headers["Content-Type"] = "application/json"
            if authenticated and self.cookie:
                headers["Cookie"] = self.cookie
            if authenticated and method not in ("GET", "HEAD") and self.csrf_token:
                headers["X-CSRF-Token"] = self.csrf_token
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            raw = resp.read()
            return resp.status, resp_headers, raw
        finally:
            conn.close()

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        authenticated: bool = True,
    ) -> tuple[int, dict]:
        status, _, raw = self._raw_request(method, path, body, authenticated=authenticated)
        return status, json.loads(raw.decode("utf-8"))

    def _register_admin(self) -> None:
        status, headers, raw = self._raw_request(
            "POST",
            "/api/auth/register",
            {
                "full_name": "Admin Dispatch",
                "email": "admin.dispatch@enterprise.local",
                "password": "StrongPassword!123",
                "confirm_password": "StrongPassword!123",
                "accepted_terms": True,
            },
            authenticated=False,
        )
        self.assertEqual(status, 201)
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data["user"]["role"], "Admin")
        self.csrf_token = data["csrf_token"]
        cookie = SimpleCookie()
        cookie.load(headers["set-cookie"])
        self.cookie = f"helpdesk_session={cookie['helpdesk_session'].value}"

    def test_unauthenticated_protection_on_routes_and_apis(self) -> None:
        for api_path in (
            "/api/auth/me",
            "/api/state",
            "/api/tickets",
            "/api/messages",
            "/api/profile",
            "/api/channels/it-help/export?format=json",
        ):
            status, _ = self._request("GET", api_path, authenticated=False)
            self.assertEqual(status, 401, f"Expected 401 for unauthenticated {api_path}")

        for page_path in ("/dashboard", "/channels", "/triage", "/profile"):
            status, headers, _ = self._raw_request("GET", page_path, authenticated=False)
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("location"), "/login")

    def test_seeded_data_completeness_and_consistency(self) -> None:
        status, state = self._request("GET", "/api/state")
        self.assertEqual(status, 200)

        channels = state["channels"]
        self.assertEqual([c["id"] for c in channels], [c["id"] for c in CHANNELS])
        self.assertIn("retention_policy", state)
        self.assertEqual(state["retention_policy"]["retention_days"], 90)

        tickets = state["tickets"]
        categories = {t["category"] for t in tickets}
        priorities = {t["priority"] for t in tickets}
        self.assertEqual(categories, {"Password", "Network", "Software", "Billing", "Other"})
        self.assertEqual(priorities, {"High", "Medium", "Low"})
        self.assertTrue(any(t["priority"] == "High" and t["category"] == "Network" for t in tickets))

        rank = {"High": 0, "Medium": 1, "Low": 2}
        ranks = [rank[t["priority"]] for t in tickets]
        self.assertEqual(ranks, sorted(ranks))

        all_msgs = [msg for msg_list in state["messages_by_channel"].values() for msg in msg_list]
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
                "language": "en",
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

        dup_status, dup_res = self._request(
            "POST",
            "/api/tickets",
            {
                "author": "Taylor Brooks",
                "language": "en",
                "description": "Critical outage: entire network down on Floor 5 Wi-Fi and VPN",
                "client_request_id": "req-unique-1",
            },
        )
        self.assertEqual(dup_status, 200)
        self.assertTrue(dup_res["deduplicated"])
        self.assertEqual(dup_res["ticket"]["ticket_id"], ticket["ticket_id"])

        _, state = self._request("GET", "/api/state")
        matched_tickets = [t for t in state["tickets"] if t["ticket_id"] == ticket["ticket_id"]]
        self.assertEqual(len(matched_tickets), 1)
        self.assertEqual(state["tickets"][0]["ticket_id"], ticket["ticket_id"])

    def test_multilingual_tickets_route_via_http(self) -> None:
        cases = [
            ("hi", "मेरा पासवर्ड रीसेट करें खाता लॉक हो गया है", "Password", "Medium", "access-password"),
            ("kn", "ಇಡೀ ನೆಟ್‌ವರ್ಕ್ ಸ್ಥಗಿತಗೊಂಡಿದೆ ತುರ್ತು", "Network", "High", "network-ops"),
            ("ur", "انوائس پر دوہرا چارج آ گیا ہے ادائیگی ناکام", "Billing", "Medium", "billing-software"),
        ]
        for lang, desc, exp_cat, exp_prio, exp_ch in cases:
            status, res = self._request(
                "POST",
                "/api/tickets",
                {"language": lang, "description": desc},
            )
            self.assertEqual(status, 201)
            self.assertEqual(res["ticket"]["language"], lang)
            self.assertEqual(res["ticket"]["category"], exp_cat)
            self.assertEqual(res["ticket"]["priority"], exp_prio)
            self.assertEqual(res["ticket"]["channel_id"], exp_ch)
            self.assertEqual(res["message"]["channel_id"], exp_ch)

    def test_channel_message_export_and_status_persistence(self) -> None:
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

        reloaded_store = HelpdeskStore(db_path=self.db_path)
        reloaded_state = reloaded_store.get_state()
        it_msgs = reloaded_state["messages_by_channel"]["it-help"]
        self.assertTrue(any("printer access" in m["content"] for m in it_msgs))

        # Test JSON export
        s_json, h_json, raw_json = self._raw_request("GET", "/api/channels/it-help/export?format=json")
        self.assertEqual(s_json, 200)
        self.assertIn("attachment; filename=\"it-help-history-", h_json.get("content-disposition", ""))
        exported_json = json.loads(raw_json.decode("utf-8"))
        self.assertEqual(exported_json["retention_policy_days"], 90)
        self.assertTrue(any("printer access" in m["content"] for m in exported_json["messages"]))

        # Test TXT export
        s_txt, h_txt, raw_txt = self._raw_request("GET", "/api/channels/it-help/export?format=txt")
        self.assertEqual(s_txt, 200)
        self.assertIn("attachment; filename=\"it-help-history-", h_txt.get("content-disposition", ""))
        txt_str = raw_txt.decode("utf-8")
        self.assertIn("Retention Policy: Messages are automatically deleted after 90 days.", txt_str)
        self.assertIn("printer access", txt_str)

        # Admin status update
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

    def test_static_and_public_routes_served(self) -> None:
        for asset in ("/", "/login", "/signup", "/forgot-password", "/styles.css", "/app.js"):
            status, _, body = self._raw_request("GET", asset, authenticated=False)
            self.assertEqual(status, 200)
            self.assertGreater(len(body), 100)

        fav_status, _, _ = self._raw_request("GET", "/favicon.ico", authenticated=False)
        self.assertEqual(fav_status, 204)


if __name__ == "__main__":
    unittest.main(verbosity=2)
