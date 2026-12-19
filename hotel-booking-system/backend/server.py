#!/usr/bin/env python3
"""
B&R Mountain Lodge - web server

    python server.py              ->  public website:  http://localhost:8000
                                      staff area:      http://localhost:8000/admin/

Two separate areas:
  PUBLIC  (anyone)        the website + /api/...         (rooms, availability, reservation form)
  PRIVATE (staff only)    /admin/... and /api/admin/...  (bookings, customers, guests, payments)

The private area is protected on the server, in this order, on EVERY request:
  1. it must come from this computer (localhost)          -> otherwise 403 Access Denied
  2. the person must be signed in (valid session cookie)  -> otherwise redirect to login / 401
  3. changes need the CSRF token                          -> otherwise 403
  4. a forced password change must be done first          -> otherwise 403
  5. the person's ROLE must allow the action              -> otherwise 403
Hiding buttons is never relied on.

Python standard library only - nothing to install.

Options:
    --port 8000                 change the port
    --host 127.0.0.1            use 0.0.0.0 to let other computers see the PUBLIC website
                                (the staff area still only works on this computer)
    --reset                     delete hotel.db and start again with sample data (also deletes staff accounts!)
    --reset-password USERNAME   set a new password for a staff account, then exit
"""
import argparse
import hmac
import json
import mimetypes
import posixpath
import re
import socket
import sys
import traceback
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import admin_api
import public_api
import security
from common import ApiError
from database import connect, init_db

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent                       # the website lives one folder up
ADMIN_DIR = ROOT / "admin"
MAX_BODY_BYTES = 64 * 1024

# Only these top-level folders of the website are served publicly. Everything else
# (backend/, admin/, hidden files, ...) can never be reached through the public side.
PUBLIC_DIRS = {"css", "js", "images"}

# The staff pages: URL -> file inside admin/. Nothing else in admin/ is ever served.
ADMIN_PAGES = {
    "/admin": "index.html",
    "/admin/index.html": "index.html",
    "/admin/login.html": "login.html",
    "/admin/login.js": "login.js",
    "/admin/admin.js": "admin.js",
    "/admin/admin.css": "admin.css",
}
PRE_LOGIN_FILES = {"login.html", "login.js", "admin.css"}      # needed to show the sign-in page

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}

ACCESS_DENIED_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Access denied</title>
<style>body{font-family:Segoe UI,Arial,sans-serif;background:#F5EBDD;color:#172A3A;display:flex;min-height:100vh;
align-items:center;justify-content:center;margin:0;padding:1.5rem}main{max-width:30rem;background:#fff;padding:2.2rem;
border-radius:16px;box-shadow:0 10px 30px rgba(23,42,58,.12)}h1{margin:0 0 .6rem;color:#1F4D3A}p{line-height:1.5}</style></head>
<body><main><h1>Access denied</h1><p>The staff area can only be opened on the hotel's own computer.</p>
<p><a href="/">Back to the public website</a></p></main></body></html>"""


# ---------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "BRLodge/2.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        sys.stderr.write("  %s %s\n" % (self.command, self.path.split("?")[0]))

    # ----- low-level output -----
    def _send(self, status, body, content_type, headers=None, private=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        if private:
            self.send_header("Cache-Control", "no-store")
            self.send_header("Pragma", "no-cache")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, payload, headers=None, private=False):
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8", headers, private)

    def _text(self, status, message):
        self._send(status, message.encode("utf-8"), "text/plain; charset=utf-8")

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()

    def _api_error(self, err, private=False, headers=None):
        payload = {"error": err.message}
        if err.code:
            payload["code"] = err.code
        merged = dict(headers or {})
        merged.update(err.headers)
        self._json(err.status, payload, merged, private)

    def _access_denied(self, as_json):
        if as_json:
            self._json(403, {"error": "Access denied. The staff area is only available on the hotel's own computer."}, private=True)
        else:
            self._send(403, ACCESS_DENIED_PAGE.encode("utf-8"), "text/html; charset=utf-8", private=True)

    # ----- request helpers -----
    def _client_ip(self):
        return self.client_address[0]

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "Request too large.")
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(415, "Requests must be sent as JSON.")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "Request body must be valid JSON.")
        if not isinstance(data, dict):
            raise ApiError(400, "Request body must be a JSON object.")
        return data

    def _session_token(self):
        header = self.headers.get("Cookie")
        if not header:
            return None
        try:
            cookie = SimpleCookie(header)
        except Exception:
            return None
        morsel = cookie.get(security.COOKIE_NAME)
        return morsel.value if morsel else None

    @staticmethod
    def _session_cookie(token):
        return "%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d" % (
            security.COOKIE_NAME, token, security.SESSION_MAX_SECONDS)

    @staticmethod
    def _expired_cookie():
        return "%s=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0" % security.COOKIE_NAME

    def _check_same_origin(self):
        """Browsers send Origin on cross-site requests. If it is not this very site, refuse."""
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != (self.headers.get("Host") or ""):
            raise ApiError(403, "Cross-site requests are not allowed.")

    # ----- main router -----
    def _route(self, method):
        raw_path, _, query_text = self.path.partition("?")
        path = posixpath.normpath(re.sub(r"/+", "/", unquote(raw_path.split("#")[0])) or "/")
        if not path.startswith("/"):
            path = "/" + path
        low = path.lower()
        query = parse_qs(query_text)

        is_staff_api = low == "/api/admin" or low.startswith("/api/admin/")
        is_staff_page = low == "/admin" or low.startswith("/admin/")

        if is_staff_api or is_staff_page:
            # RULE 1: the private area exists only for this computer
            if not security.is_local_request(self._client_ip(), self.headers.get("Host")):
                return self._access_denied(as_json=is_staff_api)
            if is_staff_api:
                return self._staff_api(method, path, low, query)
            if method not in ("GET", "HEAD"):
                return self._text(405, "Method not allowed")
            return self._staff_page(raw_path, low)

        if low == "/api" or low.startswith("/api/"):
            return self._public_api(method, low, query)

        if method not in ("GET", "HEAD"):
            return self._text(405, "Method not allowed")
        return self._public_static(path)

    # ----- public API -----
    def _public_api(self, method, path, query):
        try:
            if method == "OPTIONS":
                return self._send(204, b"", "text/plain", self._cors_headers(preflight=True))
            body = self._read_json() if method == "POST" else None
            with closing(connect()) as conn:
                status, payload = public_api.dispatch(method, path, query, body, conn, self._client_ip())
            self._json(status, payload, self._cors_headers(), private=False)
        except ApiError as err:
            self._api_error(err, headers=self._cors_headers())
        except Exception:
            traceback.print_exc()
            self._json(500, {"error": "Something went wrong on the server."}, self._cors_headers())

    @staticmethod
    def _cors_headers(preflight=False):
        # Public data only. (The staff API never sends CORS headers.)
        headers = {"Access-Control-Allow-Origin": "*"}
        if preflight:
            headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            headers["Access-Control-Allow-Headers"] = "Content-Type"
        return headers

    # ----- staff API -----
    def _staff_api(self, method, path, low, query):
        try:
            if method not in ("GET", "POST", "PUT"):
                raise ApiError(405, "Method not allowed.")
            body = None
            if method in ("POST", "PUT"):
                self._check_same_origin()
                body = self._read_json()
            ip = self._client_ip()

            with closing(connect()) as conn:
                # sign in: the only staff route that does not need a session
                if low == "/api/admin/login" and method == "POST":
                    staff = security.authenticate(conn, body.get("username"), body.get("password"), ip)
                    token, csrf = security.create_session(conn, staff["staff_id"])
                    return self._json(200, admin_api.me_payload(staff, csrf),
                                      {"Set-Cookie": self._session_cookie(token)}, private=True)

                # RULE 2: valid session
                token = self._session_token()
                session = security.load_session(conn, token)
                if session is None:
                    raise ApiError(401, "Please sign in.", code="not_signed_in")
                staff = session["staff"]

                # RULE 3: CSRF token on every change
                if method in ("POST", "PUT"):
                    sent = self.headers.get("X-CSRF-Token") or ""
                    if not hmac.compare_digest(sent, session["csrf"]):
                        raise ApiError(403, "Security check failed. Please reload the page.", code="csrf")

                # RULE 4: forced password change
                if staff["must_change_password"] and low not in (
                        "/api/admin/me", "/api/admin/logout", "/api/admin/password"):
                    raise ApiError(403, "You must choose a new password before continuing.",
                                   code="password_change_required")

                if low == "/api/admin/logout" and method == "POST":
                    security.destroy_session(conn, token)
                    security.audit(conn, staff["username"], "logout", "", ip)
                    return self._json(200, {"ok": True}, {"Set-Cookie": self._expired_cookie()}, private=True)

                # RULE 5: role permissions are checked inside admin_api.dispatch
                ctx = {"staff": staff, "csrf": session["csrf"], "token_hash": session["token_hash"], "ip": ip}
                status, payload = admin_api.dispatch(method, path, query, body, conn, ctx)
            self._json(status, payload, private=True)
        except ApiError as err:
            self._api_error(err, private=True)
        except Exception:
            traceback.print_exc()
            self._json(500, {"error": "Something went wrong on the server."}, private=True)

    # ----- staff pages -----
    def _staff_page(self, raw_path, low):
        if raw_path.rstrip("/").lower() == "/admin" and not raw_path.endswith("/"):
            return self._redirect("/admin/")          # so relative links keep working
        name = ADMIN_PAGES.get(low)
        if name is None:
            return self._text(404, "Not found")
        with closing(connect()) as conn:
            session = security.load_session(conn, self._session_token())
        if name == "login.html" and session is not None:
            return self._redirect("/admin/")
        if name not in PRE_LOGIN_FILES and session is None:
            return self._redirect("/admin/login.html")     # not signed in -> login page
        return self._serve_file(ADMIN_DIR / name, private=True)

    # ----- public static files -----
    def _public_static(self, path):
        rel = path.lstrip("/") or "index.html"
        target = (ROOT / rel).resolve()
        try:
            parts = target.relative_to(ROOT).parts
        except ValueError:
            return self._text(404, "Not found")
        allowed = (len(parts) == 1 and parts[0] == "index.html") or \
                  (len(parts) > 1 and parts[0].lower() in PUBLIC_DIRS)
        if not allowed or any(p.startswith(".") for p in parts):
            return self._text(404, "Not found")
        self._serve_file(target, private=False)

    def _serve_file(self, target, private):
        if not target.is_file():
            return self._text(404, "Not found")
        data = target.read_bytes()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype, headers=None if private else {"Cache-Control": "no-cache"}, private=private)

    # ----- verbs -----
    def do_GET(self): self._route("GET")
    def do_HEAD(self): self._route("HEAD")
    def do_POST(self): self._route("POST")
    def do_PUT(self): self._route("PUT")
    def do_OPTIONS(self): self._route("OPTIONS")


# ---------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="B&R Mountain Lodge web server")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--reset", action="store_true", help="re-create the database with sample data")
    parser.add_argument("--reset-password", metavar="USERNAME", help="set a new password for a staff account")
    args = parser.parse_args()

    init_db(reset=args.reset)

    if args.reset_password:
        with closing(connect()) as conn:
            sys.exit(0 if security.reset_password_from_console(conn, args.reset_password) else 1)

    with closing(connect()) as conn:
        security.ensure_initial_admin(conn)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    shown = "localhost" if args.host in ("127.0.0.1", "localhost") else args.host
    if args.host == "0.0.0.0":                         # show the address other devices should type
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect(("10.255.255.255", 1))       # no data is sent; this only picks the Wi-Fi/LAN address
            shown = probe.getsockname()[0]
            probe.close()
        except OSError:
            pass
    print("B&R Mountain Lodge is running   (Ctrl+C to stop)")
    print("  Public website:  http://%s:%d/" % (shown, args.port))
    print("  Staff area:      http://localhost:%d/admin/   (this computer only)" % args.port)
    if args.host not in ("127.0.0.1", "localhost"):
        print("  NOTE: listening on %s - the public site is reachable from other computers; the staff area is not." % args.host)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
