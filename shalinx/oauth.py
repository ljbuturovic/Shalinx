"""Local callback for Supabase's browser OAuth PKCE flow."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import hmac
import secrets
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser


CALLBACK_PATH = "/auth/callback"
TIMEOUT_SECONDS = 120


class OAuthCancelled(Exception):
    pass


class OAuthCallback:
    def __init__(self):
        self.nonce = secrets.token_urlsafe(32)
        self.code: str | None = None
        self.error: str | None = None
        self.cancelled = threading.Event()
        callback = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass  # HTTP request targets may contain authorization codes.

            def do_GET(self):
                parsed = urlsplit(self.path)
                fields = parse_qs(parsed.query, keep_blank_values=True)
                valid = (parsed.path == CALLBACK_PATH
                         and hmac.compare_digest(fields.get("state", [""])[0], callback.nonce)
                         and len(fields.get("state", [])) == 1)
                if not valid or callback.code is not None or callback.error is not None:
                    self._reply(400, "This sign-in request was not expected.")
                    return
                if fields.get("error"):
                    callback.error = "The provider sign-in was canceled or denied."
                    self._reply(200, "Return to Shalinx to try again.")
                    return
                codes = fields.get("code", [])
                if len(codes) != 1 or not codes[0]:
                    self._reply(400, "The sign-in response was incomplete.")
                    return
                callback.code = codes[0]
                self._reply(200, "Sign-in received. Return to Shalinx.")

            def _reply(self, status: int, message: str):
                body = ("<!doctype html><meta charset='utf-8'><title>Shalinx</title>"
                        f"<p>{message}</p>").encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 0.2
        self.redirect_to = (f"http://127.0.0.1:{self.server.server_port}"
                            f"{CALLBACK_PATH}?state={self.nonce}")

    def cancel(self):
        self.cancelled.set()

    def wait(self, authorization_url: str, browser_open=webbrowser.open) -> str:
        try:
            if self.cancelled.is_set():
                raise OAuthCancelled()
            if not browser_open(authorization_url):
                raise RuntimeError("Could not open the browser. Check your desktop browser setting.")
            deadline = time.monotonic() + TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if self.cancelled.is_set():
                    raise OAuthCancelled()
                self.server.handle_request()
                if self.error:
                    raise ValueError(self.error)
                if self.code:
                    return self.code
            raise TimeoutError("Sign-in timed out. Try again.")
        finally:
            self.server.server_close()

    def close(self):
        self.cancelled.set()
        self.server.server_close()
