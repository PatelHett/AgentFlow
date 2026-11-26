"""A tiny fake OpenAI-compatible server for the Playwright suite (ADR-023). No network, no real key.

It answers POST /v1/chat/completions with a fixed "OK" completion when the bearer token equals
E2E_PROVIDER_KEY, and 401 otherwise, so a passing test proves the key typed in the UI was stored,
decrypted and sent upstream.

Usage: uv run python apps/web/e2e/support/fake_llm_server.py [port]
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

E2E_PROVIDER_KEY = "e2e-provider-key-5f3a9c"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server API; used by Playwright's readiness probe
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        self.rfile.read(int(self.headers.get("content-length", "0")))
        if self.headers.get("authorization") != f"Bearer {E2E_PROVIDER_KEY}":
            status, body = 401, {"error": {"message": "invalid api key"}}
        else:
            status, body = (
                200,
                {
                    "model": "fake-model",
                    "choices": [{"message": {"role": "assistant", "content": "OK"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                },
            )
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


if __name__ == "__main__":
    HTTPServer(
        ("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8101), Handler
    ).serve_forever()
