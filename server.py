"""Production HTTP server for Enterprise IT Helpdesk & Incident Command (7A + 8A)."""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import signal
import threading
import time
import uuid
from collections import defaultdict, deque
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict, Optional
from urllib.parse import parse_qs, urlparse

from auth import SESSION_COOKIE_NAME, constant_time_equals, send_password_reset_email
from config import AppConfig
from store import AuthError, DuplicateEmailError, HelpdeskStore
from triage import export_rules_for_client

logger = logging.getLogger("helpdesk.server")

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)

PUBLIC_PAGE_ROUTES = {"/", "/index.html", "/login", "/signup", "/forgot-password", "/reset-password"}
PROTECTED_PAGE_ROUTES = {"/dashboard", "/channels", "/triage", "/profile"}


class SlidingWindowRateLimiter:
    """Thread-safe per-IP sliding-window rate limiter (requests per 60s)."""

    def __init__(self, max_requests_per_minute: int) -> None:
        self.limit = max(0, max_requests_per_minute)
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        if self.limit <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(60.0 - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0


class PayloadTooLargeError(ValueError):
    pass


class UnsupportedMediaTypeError(ValueError):
    pass


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class HelpdeskRequestHandler(BaseHTTPRequestHandler):
    store: HelpdeskStore
    config: AppConfig
    rate_limiter: SlidingWindowRateLimiter
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _client_ip(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For", "").strip()
        if forwarded:
            return forwarded.split(",")[0].strip()
        return self.client_address[0] if self.client_address else "unknown"

    def _is_secure_request(self) -> bool:
        setting = self.config.cookie_secure
        if setting in ("1", "true", "yes"):
            return True
        if setting in ("0", "false", "no"):
            return False
        proto = self.headers.get("X-Forwarded-Proto", "").strip().lower()
        return proto == "https"

    def _read_session_cookie(self) -> Optional[str]:
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw_cookie)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _session_cookie_header(self, token: str, max_age_seconds: int) -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}={token}",
            "HttpOnly",
            "SameSite=Lax",
            "Path=/",
            f"Max-Age={max(60, int(max_age_seconds))}",
        ]
        if self._is_secure_request():
            parts.append("Secure")
        return "; ".join(parts)

    def _clear_cookie_header(self) -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}=",
            "HttpOnly",
            "SameSite=Lax",
            "Path=/",
            "Max-Age=0",
        ]
        if self._is_secure_request():
            parts.append("Secure")
        return "; ".join(parts)

    def _apply_common_headers(self, request_id: str, cache_control: str = "no-store") -> None:
        self.send_header("X-Request-Id", request_id)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP_POLICY)
        self.send_header("Cache-Control", cache_control)

    def _send_json(
        self,
        status: int,
        payload: Dict[str, Any],
        request_id: str,
        *,
        etag: Optional[str] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if status >= 400:
            # Close keep-alive connection on errors so unread request bodies cannot desync HTTP/1.1 parsing.
            self.close_connection = True
            self.send_header("Connection", "close")
        if etag:
            self.send_header("ETag", etag)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self._apply_common_headers(request_id, cache_control="no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_bytes_download(
        self,
        data: bytes,
        content_type: str,
        filename: str,
        request_id: str,
    ) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self._apply_common_headers(request_id, cache_control="no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_redirect(self, location: str, request_id: str) -> int:
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self._apply_common_headers(request_id, cache_control="no-store")
        self.end_headers()
        return HTTPStatus.FOUND

    def _send_not_modified(self, request_id: str, etag: str) -> None:
        self.send_response(HTTPStatus.NOT_MODIFIED)
        self.send_header("ETag", etag)
        self._apply_common_headers(request_id, cache_control="no-store")
        self.end_headers()

    def _read_json_body(self) -> Dict[str, Any]:
        content_type = self.headers.get("Content-Type", "")
        if "application/json" not in content_type.lower():
            raise UnsupportedMediaTypeError("Content-Type must be application/json.")

        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise ValueError("Missing Content-Length header.")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc

        if length < 0:
            raise ValueError("Negative Content-Length header.")
        if length > self.config.max_body_bytes:
            raise PayloadTooLargeError(
                f"Request body exceeds maximum allowed size of {self.config.max_body_bytes} bytes."
            )
        if length == 0:
            return {}

        raw = self.rfile.read(length)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object.")
        return parsed

    def _check_rate_limit(self, request_id: str) -> bool:
        allowed, retry_after = self.rate_limiter.allow(self._client_ip())
        if not allowed:
            self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"error": "Rate limit exceeded. Please retry shortly."},
                request_id,
                extra_headers={"Retry-After": str(retry_after)},
            )
            return False
        return True

    def _current_session(self) -> Optional[Dict[str, Any]]:
        token = self._read_session_cookie()
        if not token:
            return None
        return self.store.get_session_context(token)

    def _require_auth(self, request_id: str) -> Optional[Dict[str, Any]]:
        ctx = self._current_session()
        if not ctx:
            self._send_json(
                HTTPStatus.UNAUTHORIZED,
                {"error": "Authentication required. Please sign in."},
                request_id,
            )
            return None
        return ctx

    def _require_csrf(self, session_ctx: Dict[str, Any], request_id: str) -> bool:
        header_token = self.headers.get("X-CSRF-Token", "").strip()
        if not constant_time_equals(header_token, session_ctx["csrf_token"]):
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Invalid or missing CSRF token."},
                request_id,
            )
            return False
        return True

    def _require_admin(self, session_ctx: Dict[str, Any], request_id: str) -> bool:
        if session_ctx["user"]["role"] != "Admin":
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Administrator access is required for this action."},
                request_id,
            )
            return False
        return True

    def _handle_request(self, method: str) -> None:
        started = time.perf_counter()
        request_id = self.headers.get("X-Request-Id", "").strip() or uuid.uuid4().hex[:12]
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        status_code = HTTPStatus.OK

        try:
            if method in ("GET", "HEAD"):
                status_code = self._dispatch_get(path, query, request_id)
            elif method == "POST":
                status_code = self._dispatch_post(path, request_id)
            elif method == "PATCH":
                status_code = self._dispatch_patch(path, request_id)
            else:
                self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed."}, request_id)
                status_code = HTTPStatus.METHOD_NOT_ALLOWED
        except Exception:
            logger.exception("Unhandled error [%s] %s %s", request_id, method, path)
            status_code = HTTPStatus.INTERNAL_SERVER_ERROR
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "Internal server error."},
                request_id,
            )
        finally:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "request_id=%s ip=%s method=%s path=%s status=%s duration_ms=%s",
                request_id,
                self._client_ip(),
                method,
                path,
                int(status_code),
                elapsed_ms,
            )

    def do_HEAD(self) -> None:
        self._handle_request("HEAD")

    def do_GET(self) -> None:
        self._handle_request("GET")

    def do_POST(self) -> None:
        self._handle_request("POST")

    def do_PATCH(self) -> None:
        self._handle_request("PATCH")

    def _dispatch_get(self, path: str, query: Dict[str, list[str]], request_id: str) -> int:
        if path == "/api/health":
            health = self.store.get_health()
            self._send_json(HTTPStatus.OK, health, request_id)
            return HTTPStatus.OK

        if path == "/api/auth/session":
            ctx = self._current_session()
            if not ctx:
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": False,
                        "user": None,
                        "email_configured": self.config.email_configured,
                    },
                    request_id,
                )
                return HTTPStatus.OK
            self._send_json(
                HTTPStatus.OK,
                {
                    "authenticated": True,
                    "user": ctx["user"],
                    "csrf_token": ctx["csrf_token"],
                    "email_configured": self.config.email_configured,
                    "triage_rules": export_rules_for_client(),
                },
                request_id,
            )
            return HTTPStatus.OK

        if path == "/api/auth/me":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            self._send_json(
                HTTPStatus.OK,
                {
                    "authenticated": True,
                    "user": ctx["user"],
                    "csrf_token": ctx["csrf_token"],
                },
                request_id,
            )
            return HTTPStatus.OK

        if path == "/api/triage/rules":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            self._send_json(HTTPStatus.OK, export_rules_for_client(), request_id)
            return HTTPStatus.OK

        if path == "/api/state":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            # Run retention purge check before computing state/ETag so expired messages vanish immediately.
            self.store.purge_expired_messages()
            current_etag = f'"v-{self.store.get_state_version()}"'
            client_etag = self.headers.get("If-None-Match", "").strip()
            if client_etag and client_etag == current_etag:
                self._send_not_modified(request_id, current_etag)
                return HTTPStatus.NOT_MODIFIED
            state = self.store.get_state()
            state["triage_rules"] = export_rules_for_client()
            etag = f'"v-{state["state_version"]}"'
            self._send_json(HTTPStatus.OK, state, request_id, etag=etag)
            return HTTPStatus.OK

        if path == "/api/tickets":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            state = self.store.get_state()
            self._send_json(HTTPStatus.OK, {"tickets": state["tickets"]}, request_id)
            return HTTPStatus.OK

        if path == "/api/messages":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            state = self.store.get_state()
            self._send_json(
                HTTPStatus.OK,
                {
                    "messages_by_channel": state["messages_by_channel"],
                    "retention_policy": state["retention_policy"],
                },
                request_id,
            )
            return HTTPStatus.OK

        export_match = re.fullmatch(r"/api/channels/([a-z0-9-]+)/export", path)
        if export_match:
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            channel_id = export_match.group(1)
            fmt = (query.get("format") or ["json"])[0]
            try:
                content_bytes, content_type, filename = self.store.export_channel_messages(
                    channel_id,
                    fmt,
                    exported_by=f"{ctx['user']['full_name']} ({ctx['user']['email']})",
                )
                self._send_bytes_download(content_bytes, content_type, filename, request_id)
                return HTTPStatus.OK
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if path == "/api/profile":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            self._send_json(HTTPStatus.OK, {"user": ctx["user"]}, request_id)
            return HTTPStatus.OK

        if path == "/api/admin/users":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            if not self._require_admin(ctx, request_id):
                return HTTPStatus.FORBIDDEN
            users = self.store.list_users()
            self._send_json(HTTPStatus.OK, {"users": users}, request_id)
            return HTTPStatus.OK

        if path == "/api/admin/audit":
            ctx = self._require_auth(request_id)
            if not ctx:
                return HTTPStatus.UNAUTHORIZED
            if not self._require_admin(ctx, request_id):
                return HTTPStatus.FORBIDDEN
            logs = self.store.list_audit_logs(limit=60)
            self._send_json(HTTPStatus.OK, {"logs": logs}, request_id)
            return HTTPStatus.OK

        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self._apply_common_headers(request_id, cache_control="public, max-age=86400")
            self.end_headers()
            return HTTPStatus.NO_CONTENT

        if path in PROTECTED_PAGE_ROUTES:
            ctx = self._current_session()
            if not ctx:
                return self._send_redirect("/login", request_id)
            return self._serve_static_file("index.html", request_id)

        if path in PUBLIC_PAGE_ROUTES:
            return self._serve_static_file("index.html", request_id)

        return self._serve_static(path, request_id)

    def _dispatch_post(self, path: str, request_id: str) -> int:
        allowed_post_paths = {
            "/api/auth/register",
            "/api/auth/login",
            "/api/auth/logout",
            "/api/auth/forgot-password",
            "/api/auth/reset-password",
            "/api/tickets",
            "/api/messages",
            "/api/profile/password",
            "/api/admin/retention/purge",
        }
        if path not in allowed_post_paths:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."}, request_id)
            return HTTPStatus.NOT_FOUND

        if not self._check_rate_limit(request_id):
            return HTTPStatus.TOO_MANY_REQUESTS

        if path == "/api/auth/logout":
            ctx = self._current_session()
            if ctx and not self._require_csrf(ctx, request_id):
                return HTTPStatus.FORBIDDEN
            raw_len = self.headers.get("Content-Length")
            if raw_len and raw_len.isdigit() and 0 < int(raw_len) <= self.config.max_body_bytes:
                self.rfile.read(int(raw_len))
            self.store.logout_session(self._read_session_cookie())
            self._send_json(
                HTTPStatus.OK,
                {"ok": True},
                request_id,
                extra_headers={"Set-Cookie": self._clear_cookie_header()},
            )
            return HTTPStatus.OK

        try:
            body = self._read_json_body()
        except UnsupportedMediaTypeError as exc:
            self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": str(exc)}, request_id)
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE
        except PayloadTooLargeError as exc:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)}, request_id)
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE
        except (ValueError, UnicodeDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON body: {exc}"}, request_id)
            return HTTPStatus.BAD_REQUEST

        if path == "/api/auth/register":
            try:
                result = self.store.register_user(
                    full_name=body.get("full_name", ""),
                    email=body.get("email", ""),
                    password=body.get("password", ""),
                    confirm_password=body.get("confirm_password", ""),
                    accepted_terms=bool(body.get("accepted_terms", False)),
                    remember_me=bool(body.get("remember_me", False)),
                )
                cookie_hdr = self._session_cookie_header(
                    result["session_token"],
                    result["max_age_seconds"],
                )
                self._send_json(
                    HTTPStatus.CREATED,
                    {
                        "authenticated": True,
                        "user": result["user"],
                        "csrf_token": result["csrf_token"],
                        "expires_at": result["expires_at"],
                    },
                    request_id,
                    extra_headers={"Set-Cookie": cookie_hdr},
                )
                return HTTPStatus.CREATED
            except DuplicateEmailError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)}, request_id)
                return HTTPStatus.CONFLICT
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if path == "/api/auth/login":
            try:
                result = self.store.authenticate_user(
                    email=body.get("email", ""),
                    password=body.get("password", ""),
                    remember_me=bool(body.get("remember_me", False)),
                )
                cookie_hdr = self._session_cookie_header(
                    result["session_token"],
                    result["max_age_seconds"],
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": True,
                        "user": result["user"],
                        "csrf_token": result["csrf_token"],
                        "expires_at": result["expires_at"],
                    },
                    request_id,
                    extra_headers={"Set-Cookie": cookie_hdr},
                )
                return HTTPStatus.OK
            except AuthError as exc:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": str(exc)}, request_id)
                return HTTPStatus.UNAUTHORIZED
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if path == "/api/auth/forgot-password":
            try:
                email = body.get("email", "")
                reset_info = self.store.create_password_reset_token(email)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

            if not self.config.email_configured:
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "email_configured": False,
                        "delivery_status": "not_configured",
                        "message": (
                            "Email delivery is not configured on this server. "
                            "Configure HELPDESK_SMTP_HOST and HELPDESK_SMTP_FROM (plus optional SMTP credentials) "
                            "to send outgoing password reset links."
                        ),
                    },
                    request_id,
                )
                return HTTPStatus.OK

            if reset_info:
                base_url = self.config.app_base_url or f"http://{self.headers.get('Host', '127.0.0.1:8000')}"
                reset_url = f"{base_url}/reset-password?token={reset_info['raw_token']}"
                try:
                    send_password_reset_email(
                        self.config,
                        recipient_email=reset_info["user"]["email"],
                        full_name=reset_info["user"]["full_name"],
                        reset_url=reset_url,
                        expires_minutes=self.config.reset_token_ttl_minutes,
                    )
                except Exception as exc:
                    logger.exception("SMTP reset delivery failed [%s]: %s", request_id, exc)
                    self._send_json(
                        HTTPStatus.BAD_GATEWAY,
                        {
                            "error": "Unable to deliver password reset email via configured SMTP server.",
                            "email_configured": True,
                            "delivery_status": "failed",
                        },
                        request_id,
                    )
                    return HTTPStatus.BAD_GATEWAY

            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "email_configured": True,
                    "delivery_status": "sent",
                    "message": (
                        "If an account exists for that work email, a single-use password reset link "
                        f"valid for {self.config.reset_token_ttl_minutes} minutes has been sent."
                    ),
                },
                request_id,
            )
            return HTTPStatus.OK

        if path == "/api/auth/reset-password":
            try:
                self.store.reset_password_with_token(
                    token=body.get("token", ""),
                    new_password=body.get("new_password", ""),
                    confirm_password=body.get("confirm_password", ""),
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "message": "Your password has been updated. You can now sign in with your new password.",
                    },
                    request_id,
                )
                return HTTPStatus.OK
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        # Remaining POST routes require authentication + CSRF
        ctx = self._require_auth(request_id)
        if not ctx:
            return HTTPStatus.UNAUTHORIZED
        if not self._require_csrf(ctx, request_id):
            return HTTPStatus.FORBIDDEN

        user = ctx["user"]

        if path == "/api/tickets":
            try:
                # Members always submit under their authenticated name; Admins may dispatch on behalf of another user.
                author = (
                    body.get("author")
                    if (user["role"] == "Admin" and isinstance(body.get("author"), str) and body.get("author").strip())
                    else user["full_name"]
                )
                result = self.store.create_ticket(
                    description=body.get("description", ""),
                    author=author,
                    language=body.get("language", user.get("preferred_language", "en")),
                    client_request_id=body.get("client_request_id"),
                    created_by_user_id=user["id"],
                )
                status = HTTPStatus.OK if result["deduplicated"] else HTTPStatus.CREATED
                self._send_json(status, result, request_id)
                return status
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if path == "/api/messages":
            try:
                author = (
                    body.get("author")
                    if (user["role"] == "Admin" and isinstance(body.get("author"), str) and body.get("author").strip())
                    else user["full_name"]
                )
                message = self.store.post_message(
                    channel_id=body.get("channel_id", ""),
                    author=author,
                    content=body.get("content", ""),
                    client_request_id=body.get("client_request_id"),
                    created_by_user_id=user["id"],
                )
                self._send_json(HTTPStatus.CREATED, {"message": message}, request_id)
                return HTTPStatus.CREATED
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if path == "/api/profile/password":
            try:
                self.store.change_password(
                    user["id"],
                    current_password=body.get("current_password", ""),
                    new_password=body.get("new_password", ""),
                    confirm_password=body.get("confirm_password", ""),
                    keep_session_token=self._read_session_cookie(),
                )
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "Password changed successfully."},
                    request_id,
                )
                return HTTPStatus.OK
            except AuthError as exc:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": str(exc)}, request_id)
                return HTTPStatus.UNAUTHORIZED
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if path == "/api/admin/retention/purge":
            if not self._require_admin(ctx, request_id):
                return HTTPStatus.FORBIDDEN
            summary = self.store.purge_expired_messages(actor_user_id=user["id"])
            self._send_json(HTTPStatus.OK, summary, request_id)
            return HTTPStatus.OK

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."}, request_id)
        return HTTPStatus.NOT_FOUND

    def _dispatch_patch(self, path: str, request_id: str) -> int:
        ctx = self._require_auth(request_id)
        if not ctx:
            return HTTPStatus.UNAUTHORIZED
        if not self._require_csrf(ctx, request_id):
            return HTTPStatus.FORBIDDEN

        user = ctx["user"]

        ticket_match = re.fullmatch(r"/api/tickets/(INC-\d+)/status", path)
        user_role_match = re.fullmatch(r"/api/admin/users/(\d+)/role", path)
        user_status_match = re.fullmatch(r"/api/admin/users/(\d+)/status", path)

        if path != "/api/profile" and not ticket_match and not user_role_match and not user_status_match:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."}, request_id)
            return HTTPStatus.NOT_FOUND

        if not self._check_rate_limit(request_id):
            return HTTPStatus.TOO_MANY_REQUESTS

        try:
            body = self._read_json_body()
        except UnsupportedMediaTypeError as exc:
            self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": str(exc)}, request_id)
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE
        except PayloadTooLargeError as exc:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)}, request_id)
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE
        except (ValueError, UnicodeDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
            return HTTPStatus.BAD_REQUEST

        if path == "/api/profile":
            try:
                updated = self.store.update_profile(
                    user["id"],
                    full_name=body.get("full_name", user["full_name"]),
                    job_title=body.get("job_title", user["job_title"]),
                    department=body.get("department", user["department"]),
                    preferred_language=body.get("preferred_language", user["preferred_language"]),
                    notify_mentions=body.get("notify_mentions", user["notify_mentions"]),
                    notify_retention=body.get("notify_retention", user["notify_retention"]),
                )
                self._send_json(HTTPStatus.OK, {"user": updated}, request_id)
                return HTTPStatus.OK
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if ticket_match:
            if not self._require_admin(ctx, request_id):
                return HTTPStatus.FORBIDDEN
            ticket_id = ticket_match.group(1)
            try:
                ticket = self.store.update_ticket_status(
                    ticket_id,
                    body.get("status", ""),
                    actor_user_id=user["id"],
                )
                self._send_json(HTTPStatus.OK, {"ticket": ticket}, request_id)
                return HTTPStatus.OK
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)}, request_id)
                return HTTPStatus.NOT_FOUND
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if user_role_match:
            if not self._require_admin(ctx, request_id):
                return HTTPStatus.FORBIDDEN
            target_id = int(user_role_match.group(1))
            try:
                updated_user = self.store.update_user_role(
                    target_user_id=target_id,
                    new_role=body.get("role", ""),
                    actor_user_id=user["id"],
                )
                self._send_json(HTTPStatus.OK, {"user": updated_user}, request_id)
                return HTTPStatus.OK
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)}, request_id)
                return HTTPStatus.NOT_FOUND
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        if user_status_match:
            if not self._require_admin(ctx, request_id):
                return HTTPStatus.FORBIDDEN
            target_id = int(user_status_match.group(1))
            try:
                updated_user = self.store.update_user_active(
                    target_user_id=target_id,
                    is_active=body.get("is_active"),
                    actor_user_id=user["id"],
                )
                self._send_json(HTTPStatus.OK, {"user": updated_user}, request_id)
                return HTTPStatus.OK
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)}, request_id)
                return HTTPStatus.NOT_FOUND
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."}, request_id)
        return HTTPStatus.NOT_FOUND

    def _serve_static_file(self, rel_path: str, request_id: str) -> int:
        static_root = self.config.static_dir.resolve()
        target = (static_root / rel_path).resolve()
        try:
            target.relative_to(static_root)
        except ValueError:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden."}, request_id)
            return HTTPStatus.FORBIDDEN

        if not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "File not found."}, request_id)
            return HTTPStatus.NOT_FOUND

        content_type, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self._apply_common_headers(request_id, cache_control="no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        return HTTPStatus.OK

    def _serve_static(self, path: str, request_id: str) -> int:
        rel_path = "index.html" if path in ("", "/") else path.lstrip("/")
        return self._serve_static_file(rel_path, request_id)


def make_server(
    host: str | None = None,
    port: int | None = None,
    db_path: Path | str | None = None,
    config: AppConfig | None = None,
) -> ReusableThreadingHTTPServer:
    cfg = config or AppConfig.from_env()
    if host is not None or port is not None or db_path is not None:
        cfg = AppConfig(
            host=host if host is not None else cfg.host,
            port=port if port is not None else cfg.port,
            db_path=Path(db_path) if db_path is not None else cfg.db_path,
            static_dir=cfg.static_dir,
            log_level=cfg.log_level,
            max_body_bytes=cfg.max_body_bytes,
            rate_limit_rpm=cfg.rate_limit_rpm,
            seed_demo_data=cfg.seed_demo_data,
            session_ttl_hours=cfg.session_ttl_hours,
            remember_ttl_days=cfg.remember_ttl_days,
            reset_token_ttl_minutes=cfg.reset_token_ttl_minutes,
            cookie_secure=cfg.cookie_secure,
            app_base_url=cfg.app_base_url,
            admin_email=cfg.admin_email,
            message_retention_days=cfg.message_retention_days,
            retention_warning_days=cfg.retention_warning_days,
            smtp_host=cfg.smtp_host,
            smtp_port=cfg.smtp_port,
            smtp_user=cfg.smtp_user,
            smtp_password=cfg.smtp_password,
            smtp_from=cfg.smtp_from,
            smtp_use_tls=cfg.smtp_use_tls,
        )

    store = HelpdeskStore(
        db_path=cfg.db_path,
        seed_demo=cfg.seed_demo_data,
        retention_days=cfg.message_retention_days,
        retention_warning_days=cfg.retention_warning_days,
        session_ttl_hours=cfg.session_ttl_hours,
        remember_ttl_days=cfg.remember_ttl_days,
        reset_token_ttl_minutes=cfg.reset_token_ttl_minutes,
        admin_email=cfg.admin_email,
    )
    rate_limiter = SlidingWindowRateLimiter(cfg.rate_limit_rpm)

    class BoundHandler(HelpdeskRequestHandler):
        pass

    BoundHandler.store = store
    BoundHandler.config = cfg
    BoundHandler.rate_limiter = rate_limiter
    return ReusableThreadingHTTPServer((cfg.host, cfg.port), BoundHandler)


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


def main() -> None:
    cfg = AppConfig.from_env()
    configure_logging(cfg.log_level)
    server = make_server(config=cfg)
    stop_event = threading.Event()

    def _retention_worker() -> None:
        while not stop_event.wait(3600):
            try:
                server.RequestHandlerClass.store.purge_expired_messages()
            except Exception:
                logger.exception("Background retention purge failed")

    worker = threading.Thread(target=_retention_worker, daemon=True)
    worker.start()

    def _shutdown_handler(signum: int, _frame: Any) -> None:
        logger.info("Received signal %s; shutting down cleanly...", signum)
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown_handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown_handler)

    bound_host, bound_port = server.server_address
    logger.info(
        "Enterprise IT Helpdesk & Incident Command listening on http://%s:%s (db=%s)",
        bound_host,
        bound_port,
        cfg.db_path,
    )
    try:
        server.serve_forever()
    finally:
        stop_event.set()
        server.server_close()
        logger.info("Server stopped.")


if __name__ == "__main__":
    main()
