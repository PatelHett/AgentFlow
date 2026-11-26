"""Per-request trace id and structured access log (ADR-018), as pure ASGI middleware.

Replaces uvicorn's access log, which prints the query string and with it stream tokens and OAuth
state. Only method, path (no query), status and duration are logged; headers and bodies never are.
"""

import json
import logging
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agentflow_execution import new_trace_id, valid_trace_id
from agentflow_execution.json_logging import bind_trace_id, reset_trace_id

TRACE_HEADER = b"x-trace-id"
access_log = logging.getLogger("agentflow.api.access")
error_log = logging.getLogger("agentflow.api.error")


def _loggable_path(path: str) -> str:
    """The path as it may appear in logs: a webhook's public id (ADR-028) is a locator for a
    public endpoint, so it is not written down."""
    return "/hooks/{public_id}" if path.startswith("/hooks/") else path


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = dict(scope["headers"]).get(TRACE_HEADER, b"").decode("latin-1").strip().lower()
        trace_id = supplied if valid_trace_id(supplied) else new_trace_id()
        scope.setdefault("state", {})["trace_id"] = trace_id
        token = bind_trace_id(trace_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_traced(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = [(k, v) for k, v in message.get("headers", []) if k != TRACE_HEADER]
                headers.append((TRACE_HEADER, trace_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_traced)
            except Exception:
                # Log the detail (masked by the formatter); the client only gets a generic 500.
                error_log.exception("unhandled error")
                if not response_started:
                    body = json.dumps({"detail": "internal server error"}).encode()
                    await send_traced(
                        {
                            "type": "http.response.start",
                            "status": 500,
                            "headers": [
                                (b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode()),
                            ],
                        }
                    )
                    await send_traced({"type": "http.response.body", "body": body})
            access_log.info(
                "request",
                extra={
                    "fields": {
                        "method": scope["method"],
                        "path": _loggable_path(scope["path"]),
                        "status": status,
                        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    }
                },
            )
        finally:
            reset_trace_id(token)
