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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict, Optional
from urllib.parse import urlparse

from config import AppConfig
from store import HelpdeskStore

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
        if etag:
            self.send_header("ETag", etag)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self._apply_common_headers(request_id, cache_control="no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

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

    def _handle_request(self, method: str) -> None:
        started = time.perf_counter()
        request_id = self.headers.get("X-Request-Id", "").strip() or uuid.uuid4().hex[:12]
        parsed = urlparse(self.path)
        path = parsed.path
        status_code = HTTPStatus.OK

        try:
            if method in ("GET", "HEAD"):
                status_code = self._dispatch_get(path, request_id)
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

    def _dispatch_get(self, path: str, request_id: str) -> int:
        if path == "/api/health":
            health = self.store.get_health()
            self._send_json(HTTPStatus.OK, health, request_id)
            return HTTPStatus.OK

        if path == "/api/state":
            current_etag = f'"v-{self.store.get_state_version()}"'
            client_etag = self.headers.get("If-None-Match", "").strip()
            if client_etag and client_etag == current_etag:
                self._send_not_modified(request_id, current_etag)
                return HTTPStatus.NOT_MODIFIED
            state = self.store.get_state()
            etag = f'"v-{state["state_version"]}"'
            self._send_json(HTTPStatus.OK, state, request_id, etag=etag)
            return HTTPStatus.OK

        if path == "/api/tickets":
            state = self.store.get_state()
            self._send_json(HTTPStatus.OK, {"tickets": state["tickets"]}, request_id)
            return HTTPStatus.OK

        if path == "/api/messages":
            state = self.store.get_state()
            self._send_json(
                HTTPStatus.OK,
                {"messages_by_channel": state["messages_by_channel"]},
                request_id,
            )
            return HTTPStatus.OK

        return self._serve_static(path, request_id)

    def _dispatch_post(self, path: str, request_id: str) -> int:
        if path not in ("/api/tickets", "/api/messages"):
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
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON body: {exc}"}, request_id)
            return HTTPStatus.BAD_REQUEST

        if path == "/api/tickets":
            try:
                result = self.store.create_ticket(
                    description=body.get("description", ""),
                    author=body.get("author", "Jordan Lee"),
                    client_request_id=body.get("client_request_id"),
                )
                status = HTTPStatus.OK if result["deduplicated"] else HTTPStatus.CREATED
                self._send_json(status, result, request_id)
                return status
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
                return HTTPStatus.BAD_REQUEST

        try:
            message = self.store.post_message(
                channel_id=body.get("channel_id", ""),
                author=body.get("author", "Alex Rivera"),
                content=body.get("content", ""),
                client_request_id=body.get("client_request_id"),
            )
            self._send_json(HTTPStatus.CREATED, {"message": message}, request_id)
            return HTTPStatus.CREATED
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
            return HTTPStatus.BAD_REQUEST

    def _dispatch_patch(self, path: str, request_id: str) -> int:
        match = re.fullmatch(r"/api/tickets/(INC-\d+)/status", path)
        if not match:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."}, request_id)
            return HTTPStatus.NOT_FOUND

        if not self._check_rate_limit(request_id):
            return HTTPStatus.TOO_MANY_REQUESTS

        ticket_id = match.group(1)
        try:
            body = self._read_json_body()
            ticket = self.store.update_ticket_status(ticket_id, body.get("status", ""))
            self._send_json(HTTPStatus.OK, {"ticket": ticket}, request_id)
            return HTTPStatus.OK
        except UnsupportedMediaTypeError as exc:
            self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": str(exc)}, request_id)
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE
        except PayloadTooLargeError as exc:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)}, request_id)
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE
        except KeyError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)}, request_id)
            return HTTPStatus.NOT_FOUND
        except (ValueError, UnicodeDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, request_id)
            return HTTPStatus.BAD_REQUEST

    def _serve_static(self, path: str, request_id: str) -> int:
        rel_path = "index.html" if path in ("", "/") else path.lstrip("/")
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
        )

    store = HelpdeskStore(db_path=cfg.db_path, seed_demo=cfg.seed_demo_data)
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

    def _shutdown_handler(signum: int, _frame: Any) -> None:
        logger.info("Received signal %s; shutting down cleanly...", signum)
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
        server.server_close()
        logger.info("Server stopped.")


if __name__ == "__main__":
    main()
