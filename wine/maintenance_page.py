"""Fallback server when the startup integrity check fails: `python -m wine.maintenance_page`.

Serves 503 for every request instead of letting the container crash-loop: the
household sees an explanation, the healthcheck reports unhealthy, and the alert
email (queued by the startup check) says what happened. Stdlib only, so it
works even if the app itself can't import or start.
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CruControl — maintenance</title>
<meta name="color-scheme" content="light dark">
<style>
  /* Same colors as wine/static/app.css, copied: this page can't load the app's files. */
  :root { --bg: #fafafa; --text: #1b1c1f; --accent: #4a6178; --accent-soft: #e8edf2; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #141518; --text: #e8e9ec; --accent: #8fa8c0; --accent-soft: #232c35; }
  }
  body { font: 16px/1.5 system-ui, sans-serif; color: var(--text); background: var(--bg);
         max-width: 34rem; margin: 15vh auto; padding: 0 1rem; }
  h1 { font-size: 1.4rem; color: var(--accent); }
  code { background: var(--accent-soft); padding: 0 .25rem; border-radius: 3px; }
</style></head>
<body>
  <h1>CruControl is offline for maintenance</h1>
  <p>The app found a problem with its database when it started and stopped to
  protect your data. Nothing has been deleted.</p>
  <p>An alert email has been sent with details. Once the database is restored,
  delete <code>RESTORE_FAILED</code> in the data folder and restart the app.</p>
</body></html>
"""

API_BODY = {
    "error": {
        "code": "maintenance",
        "message": "The app is offline: its database failed the startup check.",
        "details": {},
    }
}


class Handler(BaseHTTPRequestHandler):
    server_version = "wine-maintenance"

    def _respond(self) -> None:
        if self.path.startswith("/api/"):
            body = json.dumps(API_BODY).encode()
            content_type = "application/json"
        else:
            body = PAGE.encode()
            content_type = "text/html; charset=utf-8"
        self.send_response(503)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Retry-After", "3600")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _respond

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write(f"maintenance: {self.address_string()} {fmt % args}\n")


def parse_bind(bind: str) -> tuple[str, int]:
    host, _, port = bind.rpartition(":")
    return host or "0.0.0.0", int(port)


def main() -> None:
    host, port = parse_bind(os.environ.get("BIND", "0.0.0.0:8000"))
    sys.stderr.write(f"maintenance: serving 503 on {host}:{port}\n")
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
