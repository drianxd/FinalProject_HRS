"""
Security for the private staff area.

  * passwords        salted PBKDF2-SHA256 hashes (never stored in plain text)
  * sessions         random token in an HttpOnly cookie; only its hash is stored in the database
  * roles            'admin' and 'front_desk', enforced on EVERY protected request
  * local only       the staff area refuses anything that does not come from this computer
  * throttling       slows down password guessing and public form spam
  * audit log        records who did what
"""
import getpass
import hashlib
import hmac
import ipaddress
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import closing

from common import ApiError

PBKDF2_ITERATIONS = 600_000
SESSION_IDLE_SECONDS = 30 * 60          # signed out after 30 minutes without activity
SESSION_MAX_SECONDS = 8 * 60 * 60       # and always after 8 hours
COOKIE_NAME = "brl_session"

ROLE_LABELS = {"admin": "Administrator", "front_desk": "Front Desk Staff"}

# What each role may do. The server checks this on every protected request.
PERMISSIONS = {
    "admin": frozenset({
        "dashboard", "bookings", "checkin", "cancel", "week", "guests", "customers", "history",
        "payments", "payments_edit", "rooms", "staff", "audit",
    }),
    "front_desk": frozenset({
        "dashboard", "bookings", "checkin", "cancel", "week", "guests", "customers", "history",
    }),
}


def require(staff, permission):
    if permission not in PERMISSIONS.get(staff["role"], frozenset()):
        raise ApiError(403, "Your role does not have access to this.")


# ---------------------------------------------------------
# Passwords
# ---------------------------------------------------------
def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return "pbkdf2_sha256$%d$%s$%s" % (PBKDF2_ITERATIONS, salt.hex(), digest.hex())


def verify_password(password, stored):
    try:
        algorithm, iterations, salt_hex, digest_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, AttributeError):
        return False


_dummy_hash = None


def _burn_time_like_a_real_check(password):
    """So 'unknown username' takes as long as 'wrong password' (stops username guessing)."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("not-a-real-password")
    verify_password(password, _dummy_hash)


def check_password_policy(password, username=""):
    if not isinstance(password, str) or len(password) < 10:
        raise ApiError(400, "Password must be at least 10 characters long.")
    if len(password) > 128:
        raise ApiError(400, "Password is too long (max 128 characters).")
    if username and username.lower() in password.lower():
        raise ApiError(400, "Password must not contain the username.")


# ---------------------------------------------------------
# Throttling (kept in memory; resets when the server restarts)
# ---------------------------------------------------------
class LoginThrottle:
    """Locks a key (e.g. a username) for a while after too many failed logins."""

    def __init__(self, max_failures, window_seconds, lock_seconds):
        self.max_failures = max_failures
        self.window = window_seconds
        self.lock_seconds = lock_seconds
        self._failures = defaultdict(list)
        self._locked_until = {}
        self._mutex = threading.Lock()

    def check(self, key):
        with self._mutex:
            until = self._locked_until.get(key)
            if until is None:
                return
            remaining = until - time.time()
            if remaining <= 0:
                del self._locked_until[key]
                return
        minutes = int(remaining // 60) + 1
        raise ApiError(429, "Too many failed sign-in attempts. Try again in %d minute(s)." % minutes,
                       headers={"Retry-After": str(int(remaining) + 1)})

    def failure(self, key):
        now = time.time()
        with self._mutex:
            recent = [t for t in self._failures[key] if now - t < self.window] + [now]
            self._failures[key] = recent
            if len(recent) >= self.max_failures:
                self._locked_until[key] = now + self.lock_seconds
                self._failures[key] = []

    def success(self, key):
        with self._mutex:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)


class RateLimiter:
    """At most `limit` events per `per_seconds` for each key (e.g. an IP address)."""

    def __init__(self, limit, per_seconds):
        self.limit = limit
        self.per_seconds = per_seconds
        self._events = defaultdict(deque)
        self._mutex = threading.Lock()

    def hit(self, key):
        now = time.time()
        with self._mutex:
            events = self._events[key]
            while events and now - events[0] > self.per_seconds:
                events.popleft()
            if len(events) >= self.limit:
                wait = int(self.per_seconds - (now - events[0])) + 1
                raise ApiError(429, "Too many requests. Please try again in a little while.",
                               headers={"Retry-After": str(wait)})
            events.append(now)


login_user_throttle = LoginThrottle(max_failures=5, window_seconds=15 * 60, lock_seconds=10 * 60)
login_ip_throttle = LoginThrottle(max_failures=30, window_seconds=15 * 60, lock_seconds=10 * 60)
booking_limiter = RateLimiter(limit=15, per_seconds=60 * 60)      # public reservation form
lookup_limiter = RateLimiter(limit=40, per_seconds=60 * 60)       # "My booking" look-ups
pay_limiter = RateLimiter(limit=20, per_seconds=60 * 60)          # online payments


# ---------------------------------------------------------
# "This computer only" check for the staff area
# ---------------------------------------------------------
LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "[::1]", "::1"}


def is_loopback_ip(ip_text):
    try:
        address = ipaddress.ip_address(str(ip_text).split("%")[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return address.is_loopback


def host_is_local(host_header):
    host = (host_header or "").strip().lower()
    host = (host.split("]")[0] + "]") if host.startswith("[") else host.split(":")[0]
    return host in LOCAL_HOSTNAMES


def is_local_request(client_ip, host_header):
    """True only if the connection comes from this very computer AND was addressed to localhost.
    (The Host check also stops 'DNS rebinding' tricks and reverse proxies on the same machine.)
    X-Forwarded-For and similar headers are deliberately never trusted."""
    return is_loopback_ip(client_ip) and host_is_local(host_header)


# ---------------------------------------------------------
# Audit log
# ---------------------------------------------------------
def audit(conn, username, action, detail="", ip=""):
    conn.execute(
        "INSERT INTO audit_log (username, action, detail, ip) VALUES (?,?,?,?)",
        (username, action, str(detail)[:300], ip),
    )


# ---------------------------------------------------------
# Login / sessions
# ---------------------------------------------------------
def authenticate(conn, username, password, ip):
    """Return the staff row for a correct username + password, or raise 401 / 429."""
    username = str(username or "").strip()[:64]
    password = password if isinstance(password, str) else ""
    key = username.lower()

    login_user_throttle.check(key)
    login_ip_throttle.check(ip)

    staff = conn.execute("SELECT * FROM staff WHERE username = ?", (username,)).fetchone()
    if staff is None:
        _burn_time_like_a_real_check(password)
        valid = False
    else:
        valid = verify_password(password, staff["password_hash"]) and bool(staff["is_active"])

    if not valid:
        login_user_throttle.failure(key)
        login_ip_throttle.failure(ip)
        audit(conn, username or None, "login_failed", "", ip)
        raise ApiError(401, "Incorrect username or password.")

    login_user_throttle.success(key)
    login_ip_throttle.success(ip)
    conn.execute("UPDATE staff SET last_login_at = datetime('now','localtime') WHERE staff_id = ?",
                 (staff["staff_id"],))
    audit(conn, staff["username"], "login", "", ip)
    return staff


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn, staff_id):
    now = time.time()
    conn.execute("DELETE FROM sessions WHERE expires_at < ? OR last_seen < ?",
                 (now, now - SESSION_IDLE_SECONDS))
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO sessions (token_hash, staff_id, csrf_token, created_at, last_seen, expires_at)"
        " VALUES (?,?,?,?,?,?)",
        (_token_hash(token), staff_id, csrf, now, now, now + SESSION_MAX_SECONDS),
    )
    return token, csrf


def load_session(conn, token):
    """Return {'staff': row, 'csrf': str, 'token_hash': str} for a valid session, else None."""
    if not token or len(token) > 200:
        return None
    token_hash = _token_hash(token)
    now = time.time()
    row = conn.execute(
        "SELECT s.csrf_token, s.last_seen, s.expires_at, st.* FROM sessions s"
        " JOIN staff st ON st.staff_id = s.staff_id WHERE s.token_hash = ?",
        (token_hash,),
    ).fetchone()
    if row is None:
        return None
    if row["expires_at"] < now or row["last_seen"] < now - SESSION_IDLE_SECONDS or not row["is_active"]:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        return None
    conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, token_hash))
    return {"staff": row, "csrf": row["csrf_token"], "token_hash": token_hash}


def destroy_session(conn, token):
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def destroy_staff_sessions(conn, staff_id, keep_token_hash=None):
    if keep_token_hash:
        conn.execute("DELETE FROM sessions WHERE staff_id = ? AND token_hash != ?", (staff_id, keep_token_hash))
    else:
        conn.execute("DELETE FROM sessions WHERE staff_id = ?", (staff_id,))


# ---------------------------------------------------------
# Accounts: first-time administrator and command-line password reset
# ---------------------------------------------------------
def ensure_initial_admin(conn):
    """On the very first run there are no accounts, so create one administrator with a
    random password, shown once in the console. It must be changed at the first sign-in."""
    if conn.execute("SELECT COUNT(*) FROM staff").fetchone()[0] > 0:
        return
    password = secrets.token_urlsafe(12)
    conn.execute(
        "INSERT INTO staff (username, full_name, role, password_hash, must_change_password)"
        " VALUES ('admin', 'Administrator', 'admin', ?, 1)",
        (hash_password(password),),
    )
    audit(conn, None, "initial_admin_created", "username admin")
    print("")
    print("=" * 66)
    print("  FIRST-TIME SETUP - administrator account created")
    print("")
    print("      Username:  admin")
    print("      Password:  %s" % password)
    print("")
    print("  Write this down now - it is shown only once.")
    print("  You will be asked to choose your own password when you sign in.")
    print("  (Forgot it later?  python server.py --reset-password admin)")
    print("=" * 66)
    print("")


def reset_password_from_console(conn, username):
    staff = conn.execute("SELECT * FROM staff WHERE username = ?", (username,)).fetchone()
    if staff is None:
        print("No staff account called '%s'." % username)
        return False
    password = getpass.getpass("New password for %s: " % staff["username"])
    if password != getpass.getpass("Type it again: "):
        print("The two passwords did not match.")
        return False
    try:
        check_password_policy(password, staff["username"])
    except ApiError as err:
        print(err.message)
        return False
    conn.execute(
        "UPDATE staff SET password_hash = ?, must_change_password = 0, is_active = 1 WHERE staff_id = ?",
        (hash_password(password), staff["staff_id"]),
    )
    destroy_staff_sessions(conn, staff["staff_id"])
    audit(conn, None, "password_reset_console", "account %s" % staff["username"])
    print("Password updated. All existing sessions for this account were signed out.")
    return True
