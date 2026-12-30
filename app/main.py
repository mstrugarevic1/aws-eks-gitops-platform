"""A small message wall: one page, messages in PostgreSQL.

GET  /         the page
POST /         save a message
GET  /healthz  200 while the process is up
GET  /readyz   200 when the database answers and the table exists, else 503
GET  /metrics  Prometheus metrics

Settings: DATABASE_URL, APP_ENV, APP_VERSION, LOG_LEVEL, PORT.
"""

import logging
import os
import signal
import socket
import threading
import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import psycopg
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

APP_ENV = os.environ.get("APP_ENV", "local")
VERSION = os.environ.get("APP_VERSION", "local")
PORT = int(os.environ.get("PORT", "8000"))
DATABASE_URL = os.environ.get("DATABASE_URL", "")
POD = socket.gethostname()

MAX_NAME = 40
MAX_MESSAGE = 140
MAX_BODY_BYTES = 4096
SHOWN_MESSAGES = 20
KEPT_MESSAGES = 200
PATHS = ("/", "/healthz", "/readyz", "/metrics")

UP = Gauge("example_app_up", "1 when the process is serving.", ["env", "version"])
DATABASE_UP = Gauge("example_app_database_up", "1 when the database answers, 0 when it does not.")
MESSAGES = Gauge("example_app_messages", "Messages stored in the database.")
REQUESTS = Counter("example_app_requests", "HTTP requests.", ["method", "path", "status"])
DURATION = Histogram("example_app_request_duration_seconds", "Time to answer a request.", ["method", "path"])

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("example-app")

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Message wall</title>
<style>
:root {{ color-scheme: light dark; --line: light-dark(#d9dde3, #3a414b); --card: light-dark(#fff, #20252c);
  --muted: light-dark(#5b6470, #a3adba); --accent: light-dark(#1f5fbf, #7db0ff); }}
* {{ box-sizing: border-box; }}
body {{ margin: 0 auto; max-width: 42rem; padding: 1.5rem 1rem; font: 1rem/1.5 system-ui, sans-serif;
  background: light-dark(#f4f6f8, #15191e); color: light-dark(#1b2026, #e8ebef); }}
h1 {{ margin: 0 0 1rem; font-size: 1.6rem; }}
form, li {{ background: var(--card); border: 1px solid var(--line); border-radius: .6rem; padding: 1rem; }}
form {{ display: grid; gap: .8rem; margin-bottom: 1.5rem; }}
label {{ display: grid; gap: .25rem; font-weight: 600; }}
input {{ width: 100%; padding: .6rem; font: inherit; color: inherit; background: transparent;
  border: 1px solid var(--muted); border-radius: .4rem; }}
button {{ justify-self: start; padding: .6rem 1.4rem; font: inherit; font-weight: 600; cursor: pointer;
  color: light-dark(#fff, #10151b); background: var(--accent); border: 0; border-radius: .4rem; }}
ul {{ display: grid; gap: .7rem; margin: 0; padding: 0; list-style: none; }}
li p {{ margin: .2rem 0 0; }}
li p, li b {{ overflow-wrap: anywhere; }}
time, footer, .empty {{ color: var(--muted); font-size: .875rem; }}
.error {{ margin: 0; color: light-dark(#b3261e, #ffb4ab); font-weight: 600; }}
footer {{ margin-top: 1.5rem; overflow-wrap: anywhere; }}
</style>
</head>
<body>
<h1>Message wall</h1>
<form method="post" action="/">
{error}
<label>Name <input name="name" value="{name}" maxlength="{max_name}" autocomplete="name" required></label>
<label>Message <input name="message" value="{message}" maxlength="{max_message}" autocomplete="off" required></label>
<button>Send</button>
</form>
<main>{messages}</main>
<footer>Version {version} · Environment {env} · Pod {pod}</footer>
</body>
</html>
"""


# ponytail: one connection per request. Add a pool if the load needs it.
def connect():
    return psycopg.connect(DATABASE_URL, connect_timeout=3, options="-c statement_timeout=5000")


def create_table():
    with connect() as conn:
        # CREATE TABLE IF NOT EXISTS can fail when two pods run it at the same
        # time, so they take turns.
        conn.execute("SELECT pg_advisory_xact_lock(1)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS messages ("
            " id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,"
            " name text NOT NULL,"
            " message text NOT NULL,"
            " created_at timestamptz NOT NULL DEFAULT now())"
        )


def create_table_with_retry():
    """The database can start later than the application."""
    while True:
        try:
            create_table()
            log.info("table is ready")
            return
        except psycopg.Error as exc:
            # Never log the message: it can contain connection details.
            log.warning("cannot create the table yet: %s", type(exc).__name__)
            time.sleep(3)


def save_message(name, message):
    with connect() as conn:
        conn.execute("INSERT INTO messages (name, message) VALUES (%s, %s)", (name, message))
        conn.execute(
            "DELETE FROM messages WHERE id <= (SELECT id FROM messages ORDER BY id DESC OFFSET %s LIMIT 1)",
            (KEPT_MESSAGES,),
        )


def latest_messages():
    with connect() as conn:
        return conn.execute(
            "SELECT name, message, created_at AT TIME ZONE 'UTC' FROM messages ORDER BY id DESC LIMIT %s",
            (SHOWN_MESSAGES,),
        ).fetchall()


def check_database():
    """Return True when the table can be read, and update the metrics."""
    try:
        with connect() as conn:
            MESSAGES.set(conn.execute("SELECT count(*) FROM messages").fetchone()[0])
        DATABASE_UP.set(1)
        return True
    except psycopg.Error as exc:
        log.warning("database check failed: %s", type(exc).__name__)
        DATABASE_UP.set(0)
        return False


def clean(value):
    """One line of text. PostgreSQL does not accept NUL characters."""
    return " ".join(value.replace("\0", "").split())


def render_page(messages, error="", name="", message=""):
    if messages:
        items = "".join(
            f"<li><b>{escape(author)}</b> <time datetime='{at:%Y-%m-%dT%H:%M:%SZ}'>{at:%d %b %Y, %H:%M} UTC</time>"
            f"<p>{escape(text)}</p></li>"
            for author, text, at in messages
        )
        shown = f"<ul>{items}</ul>"
    else:
        shown = "<p class='empty'>No messages yet.</p>"
    return PAGE.format(
        error=f"<p class='error' role='alert'>{escape(error)}</p>" if error else "",
        name=escape(name),
        message=escape(message),
        max_name=MAX_NAME,
        max_message=MAX_MESSAGE,
        messages=shown,
        version=escape(VERSION),
        env=escape(APP_ENV),
        pod=escape(POD),
    )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "example-app"
    sys_version = ""
    # Longer than the 60 seconds of the load balancer, so that side closes first.
    timeout = 75

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def do_GET(self):
        self.handle_request(self.get)

    def do_POST(self):
        self.handle_request(self.post)

    def handle_request(self, action):
        path = self.path.split("?")[0]
        # Unknown paths share one label, or a scanner could create endless metrics.
        label = path if path in PATHS else "other"
        start = time.perf_counter()
        try:
            status, body, content_type = action(path)
        except psycopg.Error as exc:
            log.warning("database error: %s", type(exc).__name__)
            status, body, content_type = self.page(503, [], "The database is not available. Try again soon.")
        DURATION.labels(self.command, label).observe(time.perf_counter() - start)
        REQUESTS.labels(self.command, label, status).inc()
        self.respond(status, body, content_type)

    def page(self, status, messages, *form):
        return status, render_page(messages, *form), "text/html; charset=utf-8"

    def text(self, status, body):
        return status, body, "text/plain; charset=utf-8"

    def get(self, path):
        if path == "/":
            return self.page(200, latest_messages())
        if path == "/healthz":
            return self.text(200, "ok\n")
        if path == "/readyz":
            return self.text(200, "ready\n") if check_database() else self.text(503, "database not available\n")
        if path == "/metrics":
            check_database()
            return 200, generate_latest().decode(), CONTENT_TYPE_LATEST
        return self.text(404, "not found\n")

    def post(self, path):
        length = self.headers.get("Content-Length", "")
        if path != "/" or not length.isdecimal() or int(length) > MAX_BODY_BYTES:
            # The body is not read, so the connection cannot be used again.
            self.close_connection = True
            if path != "/":
                return self.text(404, "not found\n")
            return self.text(413, "request too large\n") if length.isdecimal() else self.text(411, "length required\n")

        fields = parse_qs(self.rfile.read(int(length)).decode(errors="replace"))
        name = clean(fields.get("name", [""])[0])
        message = clean(fields.get("message", [""])[0])
        if not name or not message or len(name) > MAX_NAME or len(message) > MAX_MESSAGE:
            error = f"Write a name (up to {MAX_NAME} characters) and a message (up to {MAX_MESSAGE})."
            return self.page(400, latest_messages(), error, name, message)
        save_message(name, message)
        # The browser loads the page again, so a refresh does not send it twice.
        return self.text(303, "saved\n")

    def respond(self, status, body, content_type):
        payload = body.encode()
        self.send_response(status)
        if status == 303:
            self.send_header("Location", "/")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(payload)


def main():
    UP.labels(APP_ENV, VERSION).set(1)
    threading.Thread(target=create_table_with_retry, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)

    # Without this, Kubernetes kills the process after the grace period on every
    # rollout.
    def stop(_signum, _frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    log.info("version %s listens on port %s (%s)", VERSION, PORT, APP_ENV)
    server.serve_forever()
    server.server_close()
    log.info("stopped")


if __name__ == "__main__":
    main()
