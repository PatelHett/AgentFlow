"""HTTP hardening as pure ASGI middleware (ADR-018): security headers and a request size limit.

Pure ASGI (not ``BaseHTTPMiddleware``) so streamed bodies are counted as they arrive and the
headers also land on responses produced by other middleware or by error handlers.
"""

import json
from collections.abc import MutableMapping

from starlette.types import ASGIApp, Message, Receive, Scope, Send

# The API returns JSON only: it never needs to load or be framed by anything.
CONTENT_SECURITY_POLICY = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
HSTS = "max-age=63072000; includeSubDomains"


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool = False) -> None:
        self.app = app
        self._headers: dict[bytes, bytes] = {
            b"x-content-type-options": b"nosniff",
            b"x-frame-options": b"DENY",
            b"referrer-policy": b"no-referrer",
            b"content-security-policy": CONTENT_SECURITY_POLICY.encode(),
            b"cache-control": b"no-store",
            b"cross-origin-resource-policy": b"same-origin",
        }
        if hsts:
            self._headers[b"strict-transport-security"] = HSTS.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: MutableMapping[bytes, bytes] = {
                    k.lower(): v for k, v in message.get("headers", []) if k.lower() != b"server"
                }
                for name, value in self._headers.items():
                    headers.setdefault(name, value)
                message = {**message, "headers": list(headers.items())}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodyLimitMiddleware:
    """Rejects bodies over ``max_bytes`` with 413: by Content-Length up front, and by counting
    streamed chunks (chunked uploads have no Content-Length)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int,
        typed_rejections: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.app = app
        self._max = max_bytes
        # (path suffix, error code): an endpoint with its own typed 413 (ADR-030 Bundle import)
        self._typed = typed_rejections

    def _code(self, scope: Scope) -> str | None:
        path = str(scope.get("path", ""))
        return next((code for suffix, code in self._typed if path.endswith(suffix)), None)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        code = self._code(scope)
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self._max:
            await self._reject(send, code)
            return

        seen = 0
        started = False
        rejected = False

        async def counting_receive() -> Message:
            nonlocal seen, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self._max:
                    # Answer now and tell the application the client went away: it must not
                    # (and, because frameworks wrap body errors, cannot reliably) answer itself.
                    rejected = True
                    if not started:
                        await self._reject(send, code)
                    return {"type": "http.disconnect"}
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if rejected:
                return
            started = started or message["type"] == "http.response.start"
            await send(message)

        await self.app(scope, counting_receive, tracking_send)

    @staticmethod
    async def _reject(send: Send, code: str | None = None) -> None:
        payload = {"detail": "request body too large"}
        if code is not None:
            payload["code"] = code
        body = json.dumps(payload).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
