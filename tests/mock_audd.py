#!/usr/bin/env python3
"""Local-only AudD stub for the Edge Function's SHALINX_MOCK_AUDD_URL seam."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import argparse
import json


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length < 1 or length > 3 * 1024 * 1024:
            self.send_error(413)
            return
        self.rfile.read(length)  # Discard; never write or log received audio/credentials.
        payload = json.dumps({
            "status": "success",
            "result": {"title": "Mock Track", "artist": "Mock Artist"},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="127.0.0.1",
                        help="Address visible to the local Edge runtime container")
    args = parser.parse_args()
    HTTPServer((args.bind, 8765), Handler).serve_forever()
