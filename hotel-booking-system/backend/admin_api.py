"""
STAFF API - private management features.

Every route here is reached only after server.py has verified that:
  1. the request comes from this computer (localhost),
  2. there is a valid, unexpired login session,
  3. (for changes) the CSRF token is correct,
  4. the password has been changed if it had to be.
On top of that, each route below checks the ROLE with require(...).
"""
import re
import sqlite3
from datetime import date, timedelta

import security
from common import (ApiError, as_int, booking_ref, booking_status, clean_text, full_name,
                    local_now_text, parse_date, payment_ref, split_name, validate_email)
from public_api import expire_holds, room_statuses
from security import audit, require

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
PAYMENT_STATUSES = ("Paid", "Pending", "Partial", "Refunded")
HISTORY_FILTERS = ("future", "current", "archived", "cancelled", "all")


# ---------------------------------------------------------
# Payload builders
# ---------------------------------------------------------
def me_payload(staff, csrf):
    return {
        "username": staff["username"],
        "fullName": staff["full_name"],
        "role": staff["role"],
        "roleLabel": security.ROLE_LABELS[staff["role"]],
        "mustChangePassword": bool(staff["must_change_password"]),
        "permissions": sorted(security.PERMISSIONS[staff["role"]]),
        "csrf": csrf,
    }


def staff_payload(row):
    return {
        "id": row["staff_id"],
        "username": row["username"],
        "fullName": row["full_name"],
        "role": row["role"],
        "roleLabel": security.ROLE_LABELS[row["role"]],
        "isActive": bool(row["is_active"]),
        "mustChangePassword": bool(row["must_change_password"]),
        "lastLogin": row["last_login_at"],
        "createdAt": row["created_at"],
    }


def booking_summaries(conn, only_id=None):
    """Full booking details for staff: customer, guests (with their room), rooms, stay and payment state."""
    where, params = ("WHERE b.booking_id = ?", (only_id,)) if only_id else ("", ())
    rows = conn.execute(
        "SELECT b.*, c.customer_id AS c_id, c.forenames AS c_first, c.surnames AS c_last, c.email AS c_email,"
        " c.mobile_phone, c.home_phone, c.work_phone"
        " FROM bookings b JOIN customers c ON c.customer_id = b.customer_id " + where +
        " ORDER BY b.booking_id", params,
    ).fetchall()

    links = {}
    for link in conn.execute(
        "SELECT brg.booking_id, r.room_number, g.guest_id, g.forenames, g.surnames"
        " FROM booking_room_guests brg"
        " JOIN rooms r ON r.room_id = brg.room_id JOIN guests g ON g.guest_id = brg.guest_id"
        " ORDER BY r.room_number, g.guest_id"
    ):
        links.setdefault(link["booking_id"], []).append(link)

    paid_by_booking = {
        r["booking_id"]: r["paid"] for r in conn.execute(
            "SELECT booking_id, SUM(amount) AS paid FROM payments WHERE status IN ('Paid', 'Partial') GROUP BY booking_id")
    }

    payment_state = {
        p["booking_id"]: p["status"] for p in conn.execute(
            "SELECT booking_id, status FROM payments WHERE payment_id IN"
            " (SELECT MAX(payment_id) FROM payments GROUP BY booking_id)"
        )
    }

    result = []
    for b in rows:
        rooms, guests, seen = [], [], set()
        for link in links.get(b["booking_id"], []):
            if link["room_number"] not in rooms:
                rooms.append(link["room_number"])
            if link["guest_id"] not in seen:
                seen.add(link["guest_id"])
                guests.append({"id": link["guest_id"], "name": full_name(link), "room": link["room_number"]})
        if b["checked_out_at"]:
            stay = "checked_out"
        elif b["checked_in_at"]:
            stay = "checked_in"
        else:
            stay = "expected"
        status = "cancelled" if b["cancelled_at"] else booking_status(b["check_in"], b["check_out"])
        result.append({
            "id": booking_ref(b["booking_id"]),
            "dbId": b["booking_id"],
            "customer": {
                "id": b["c_id"],
                "name": full_name(b, "c_first", "c_last"),
                "email": b["c_email"],
                "phone": b["mobile_phone"] or b["home_phone"] or b["work_phone"],
            },
            "guests": guests,
            "rooms": rooms,
            "guestCount": b["guest_count"],
            "checkIn": b["check_in"],
            "checkOut": b["check_out"],
            "bookedAt": b["booked_at"][:10],
            "total": b["total_due"],
            "status": status,
            "cancelledAt": b["cancelled_at"],
            "cancelledBy": b["cancelled_by"],
            "cancelReason": b["cancel_reason"],
            "stay": stay,
            "checkedInAt": b["checked_in_at"],
            "checkedOutAt": b["checked_out_at"],
            "paymentStatus": payment_state.get(b["booking_id"], "None"),
            "confirmed": bool(b["confirmed_at"]),
            "awaitingPayment": not b["confirmed_at"] and not b["cancelled_at"],
            "holdExpiresAt": b["hold_expires_at"] if not b["confirmed_at"] and not b["cancelled_at"] else None,
            "paid": paid_by_booking.get(b["booking_id"], 0),
            "balance": max(b["total_due"] - paid_by_booking.get(b["booking_id"], 0), 0),
        })
    return result


def matches_search(text_parts, q):
    q = q.strip().lower()
    return not q or any(q in str(part).lower() for part in text_parts)


def customers_payload(conn, q=""):
    rows = conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM bookings b WHERE b.customer_id = c.customer_id) AS booking_count"
        " FROM customers c ORDER BY c.customer_id"
    )
    result = []
    for c in rows:
        item = {
            "id": c["customer_id"],
            "name": full_name(c),
            "email": c["email"],
            "phone": c["mobile_phone"] or c["home_phone"] or c["work_phone"],
            "bookingCount": c["booking_count"],
        }
        if matches_search([item["name"], item["email"], item["phone"]], q):
            result.append(item)
    return result


def customer_by_id(conn, customer_id):
    return next((c for c in customers_payload(conn) if c["id"] == customer_id), None)


def payments_payload(conn):
    rows = conn.execute(
        "SELECT p.*, m.name AS method, c.forenames AS c_first, c.surnames AS c_last,"
        " b.cancelled_at AS b_cancelled_at"
        " FROM payments p JOIN payment_methods m ON m.payment_method_id = p.payment_method_id"
        " JOIN customers c ON c.customer_id = p.customer_id"
        " JOIN bookings b ON b.booking_id = p.booking_id ORDER BY p.payment_id"
    )
    return [{
        "dbId": p["payment_id"],
        "id": payment_ref(p["payment_id"]),
        "bookingId": booking_ref(p["booking_id"]),
        "customer": full_name(p, "c_first", "c_last"),
        "amount": p["amount"],
        "date": p["paid_on"],
        "method": p["method"],
        "status": p["status"],
        "bookingCancelled": bool(p["b_cancelled_at"]),
        "note": p["comments"] or "",
    } for p in rows]


# ---------------------------------------------------------
# Views
# ---------------------------------------------------------
def dashboard(conn):
    today = date.today()
    statuses = room_statuses(conn, today.isoformat(), (today + timedelta(days=1)).isoformat())
    summaries = booking_summaries(conn)
    today_text = today.isoformat()
    occupied = sum(1 for s in statuses.values() if s == "booked")
    available = sum(1 for s in statuses.values() if s == "available")
    recent = sorted(summaries, key=lambda b: (b["bookedAt"], b["dbId"]), reverse=True)[:6]
    return {
        "totals": {
            "rooms": len(statuses),
            "availableNow": available,
            "occupied": occupied,
            "outOfService": len(statuses) - occupied - available,
            "currentGuests": sum(len(b["guests"]) for b in summaries if b["status"] == "current"),
            "upcomingBookings": sum(1 for b in summaries if b["status"] == "future"),
        },
        "checkinsToday": [b for b in summaries if b["checkIn"] == today_text and b["status"] != "cancelled"],
        "checkoutsToday": [b for b in summaries if b["checkOut"] == today_text and b["status"] != "cancelled"],
        "recent": recent,
    }


def week_guests(conn):
    today = date.today().isoformat()
    week_end = (date.today() + timedelta(days=7)).isoformat()
    rows = []
    for b in booking_summaries(conn):
        if b["status"] in ("archived", "cancelled") or b["checkIn"] > week_end or b["checkOut"] < today:
            continue
        for g in b["guests"]:
            rows.append({
                "guest": g["name"], "bookingId": b["id"], "room": g["room"],
                "checkIn": b["checkIn"], "checkOut": b["checkOut"],
                "status": b["status"], "stay": b["stay"],
            })
    return {
        "summary": {
            "guests": len(rows),
            "current": sum(1 for r in rows if r["status"] == "current"),
            "upcoming": sum(1 for r in rows if r["status"] == "future"),
        },
        "rows": rows,
    }


def guests_payload(conn, q=""):
    # For each guest show the most relevant booking: the current one, else the next upcoming
    # one, else the most recent past one.
    summaries = booking_summaries(conn)
    current = [b for b in summaries if b["status"] == "current"]
    upcoming = sorted((b for b in summaries if b["status"] == "future"), key=lambda b: b["checkIn"])
    past = sorted((b for b in summaries if b["status"] == "archived"), key=lambda b: b["checkIn"], reverse=True)
    best = {}      # guest_id -> (booking, that guest's entry in it)
    for b in current + upcoming + past:
        for g in b["guests"]:
            best.setdefault(g["id"], (b, g))
    result = []
    for g in conn.execute("SELECT * FROM guests ORDER BY guest_id"):
        booking, link = best.get(g["guest_id"], (None, None))
        item = {
            "id": g["guest_id"],
            "name": full_name(g),
            "contact": g["contact_phone"],
            "bookingId": booking["id"] if booking else None,
            "room": link["room"] if link else None,
            "checkIn": booking["checkIn"] if booking else None,
            "checkOut": booking["checkOut"] if booking else None,
        }
        if matches_search([item["name"], item["contact"], item["bookingId"] or "", item["room"] or ""], q):
            result.append(item)
    return result


# ---------------------------------------------------------
# Actions
# ---------------------------------------------------------
def check_in(conn, booking_id, ctx):
    row = conn.execute("SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Booking not found.")
    if row["cancelled_at"]:
        raise ApiError(409, "This booking was cancelled.")
    today = date.today().isoformat()
    if not row["confirmed_at"]:
        raise ApiError(409, "This booking is not confirmed yet - the guest's payment has not been received.")
    if row["checked_in_at"]:
        raise ApiError(409, "This guest is already checked in.")
    if today < row["check_in"]:
        raise ApiError(409, "Check-in opens on %s." % row["check_in"])
    if today >= row["check_out"]:
        raise ApiError(409, "This stay has already ended.")
    conn.execute("UPDATE bookings SET checked_in_at = ? WHERE booking_id = ?", (local_now_text(), booking_id))
    audit(conn, ctx["staff"]["username"], "check_in", booking_ref(booking_id), ctx["ip"])
    return booking_summaries(conn, booking_id)[0]


def check_out(conn, booking_id, ctx):
    row = conn.execute("SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Booking not found.")
    if row["cancelled_at"]:
        raise ApiError(409, "This booking was cancelled.")
    if not row["checked_in_at"]:
        raise ApiError(409, "This guest has not been checked in yet.")
    if row["checked_out_at"]:
        raise ApiError(409, "This guest is already checked out.")
    conn.execute("UPDATE bookings SET checked_out_at = ? WHERE booking_id = ?", (local_now_text(), booking_id))
    audit(conn, ctx["staff"]["username"], "check_out", booking_ref(booking_id), ctx["ip"])
    return booking_summaries(conn, booking_id)[0]


def cancel_booking(conn, booking_id, data, ctx):
    """Mark a booking as cancelled. The record is kept (history, payments) - only its room is freed."""
    reason = clean_text(data.get("reason"), "reason for cancelling", 200)
    if len(reason) < 3:
        raise ApiError(400, "Please give a short reason (at least 3 characters).")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
        if row is None:
            raise ApiError(404, "Booking not found.")
        if row["cancelled_at"]:
            raise ApiError(409, "This booking is already cancelled.")
        if row["checked_in_at"]:
            raise ApiError(409, "This guest is already checked in. Check them out instead of cancelling.")
        if row["check_out"] < date.today().isoformat():
            raise ApiError(409, "This stay has already ended, so it can't be cancelled.")
        conn.execute(
            "UPDATE bookings SET cancelled_at = ?, cancelled_by = ?, cancel_reason = ? WHERE booking_id = ?",
            (local_now_text(), ctx["staff"]["username"], reason, booking_id),
        )
        audit(conn, ctx["staff"]["username"], "booking_cancelled", "%s: %s" % (booking_ref(booking_id), reason), ctx["ip"])
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    return booking_summaries(conn, booking_id)[0]


def rooms_payload(conn):
    """Every room with its type, whether it is in service, and (if not) who took it out and why."""
    today = date.today().isoformat()
    last_out = {}
    for a in conn.execute(
        "SELECT at, username, detail FROM audit_log WHERE action = 'room_out_of_service' ORDER BY log_id"
    ):
        number, _, reason = a["detail"].partition(": ")
        last_out[number.replace("Room ", "", 1)] = {"at": a["at"], "by": a["username"], "reason": reason}
    upcoming = {}
    for r in conn.execute(
        "SELECT brg.room_id, COUNT(DISTINCT b.booking_id) AS n FROM booking_room_guests brg"
        " JOIN bookings b ON b.booking_id = brg.booking_id"
        " WHERE b.cancelled_at IS NULL AND b.checked_out_at IS NULL AND b.check_out > ?"
        " GROUP BY brg.room_id", (today,),
    ):
        upcoming[r["room_id"]] = r["n"]
    result = []
    for r in conn.execute(
        "SELECT r.*, t.name AS type_name FROM rooms r JOIN room_types t ON t.room_type_id = r.room_type_id"
        " ORDER BY r.room_number"
    ):
        item = {
            "id": r["room_id"], "number": r["room_number"], "type": r["type_name"], "floor": r["floor"],
            "maxGuests": r["max_guests"], "inService": bool(r["is_available"]),
            "activeBookings": upcoming.get(r["room_id"], 0),
        }
        if not r["is_available"]:
            item["outOfService"] = last_out.get(r["room_number"])      # None for rooms switched off before this feature
        result.append(item)
    return result


def set_room_service(conn, room_id, data, ctx):
    """Take a room out of service, or put it back. Always needs a reason, and is always logged."""
    in_service = data.get("inService")
    if not isinstance(in_service, bool):
        raise ApiError(400, "Please say whether the room is going out of service or back in service.")
    reason = clean_text(data.get("reason"), "reason", 200)
    if len(reason) < 3:
        raise ApiError(400, "Please give a short reason (at least 3 characters).")
    conn.execute("BEGIN IMMEDIATE")
    try:
        room = conn.execute("SELECT * FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
        if room is None:
            raise ApiError(404, "Room not found.")
        if bool(room["is_available"]) == in_service:
            raise ApiError(409, "Room %s is already %s." % (
                room["room_number"], "in service" if in_service else "out of service"))
        if not in_service:
            occupied = conn.execute(
                "SELECT 1 FROM booking_room_guests brg JOIN bookings b ON b.booking_id = brg.booking_id"
                " WHERE brg.room_id = ? AND b.cancelled_at IS NULL"
                " AND b.checked_in_at IS NOT NULL AND b.checked_out_at IS NULL LIMIT 1", (room_id,),
            ).fetchone()
            if occupied:
                raise ApiError(409, "Room %s has a guest checked in. Check them out first." % room["room_number"])
        conn.execute("UPDATE rooms SET is_available = ? WHERE room_id = ?", (1 if in_service else 0, room_id))
        audit(conn, ctx["staff"]["username"],
              "room_back_in_service" if in_service else "room_out_of_service",
              "Room %s: %s" % (room["room_number"], reason), ctx["ip"])
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    return next(r for r in rooms_payload(conn) if r["id"] == room_id)


def create_customer(conn, data, ctx):
    name = clean_text(data.get("name"), "full name", 80)
    email = validate_email(data.get("email"))
    phone = clean_text(data.get("phone"), "phone number", 30)
    forenames, surnames = split_name(name)
    try:
        cur = conn.execute(
            "INSERT INTO customers (forenames, surnames, email, mobile_phone) VALUES (?,?,?,?)",
            (forenames, surnames, email, phone),
        )
    except sqlite3.IntegrityError:
        raise ApiError(409, "A customer with this email already exists.")
    audit(conn, ctx["staff"]["username"], "customer_created", "customer %d" % cur.lastrowid, ctx["ip"])
    return customer_by_id(conn, cur.lastrowid)


def update_customer(conn, customer_id, data, ctx):
    name = clean_text(data.get("name"), "full name", 80)
    email = validate_email(data.get("email"))
    phone = clean_text(data.get("phone"), "phone number", 30)
    forenames, surnames = split_name(name)
    try:
        cur = conn.execute(
            "UPDATE customers SET forenames = ?, surnames = ?, email = ?, mobile_phone = ? WHERE customer_id = ?",
            (forenames, surnames, email, phone, customer_id),
        )
    except sqlite3.IntegrityError:
        raise ApiError(409, "Another customer already uses this email.")
    if cur.rowcount == 0:
        raise ApiError(404, "Customer not found.")
    audit(conn, ctx["staff"]["username"], "customer_updated", "customer %d" % customer_id, ctx["ip"])
    return customer_by_id(conn, customer_id)


def update_payment(conn, payment_id, data, ctx):
    status = str(data.get("status") or "")
    if status not in PAYMENT_STATUSES:
        raise ApiError(400, "Invalid payment status.")
    method_name = str(data.get("method") or "")
    method = conn.execute("SELECT payment_method_id FROM payment_methods WHERE name = ?", (method_name,)).fetchone()
    if method is None:
        raise ApiError(400, "Unknown payment method.")
    try:
        amount = float(data.get("amount"))
    except (TypeError, ValueError):
        raise ApiError(400, "Invalid amount.")
    if amount < 0 or amount > 10_000_000:
        raise ApiError(400, "Invalid amount.")

    payment = conn.execute("SELECT * FROM payments WHERE payment_id = ?", (payment_id,)).fetchone()
    if payment is None:
        raise ApiError(404, "Payment not found.")
    if status == "Pending":
        paid_on = None
    else:
        paid_on = payment["paid_on"] or date.today().isoformat()
    conn.execute(
        "UPDATE payments SET status = ?, payment_method_id = ?, amount = ?, paid_on = ? WHERE payment_id = ?",
        (status, method["payment_method_id"], amount, paid_on, payment_id),
    )
    audit(conn, ctx["staff"]["username"], "payment_updated", "%s -> %s" % (payment_ref(payment_id), status), ctx["ip"])
    return next(p for p in payments_payload(conn) if p["dbId"] == payment_id)


# ---------------------------------------------------------
# Own account + staff management
# ---------------------------------------------------------
def change_own_password(conn, data, ctx):
    staff = ctx["staff"]
    current = data.get("current")
    new = data.get("new")
    row = conn.execute("SELECT password_hash FROM staff WHERE staff_id = ?", (staff["staff_id"],)).fetchone()
    if not isinstance(current, str) or not security.verify_password(current, row["password_hash"]):
        audit(conn, staff["username"], "password_change_failed", "", ctx["ip"])
        raise ApiError(400, "Your current password is not correct.")
    security.check_password_policy(new, staff["username"])
    if new == current:
        raise ApiError(400, "Choose a password different from the current one.")
    conn.execute("UPDATE staff SET password_hash = ?, must_change_password = 0 WHERE staff_id = ?",
                 (security.hash_password(new), staff["staff_id"]))
    security.destroy_staff_sessions(conn, staff["staff_id"], keep_token_hash=ctx["token_hash"])
    audit(conn, staff["username"], "password_changed", "", ctx["ip"])
    fresh = conn.execute("SELECT * FROM staff WHERE staff_id = ?", (staff["staff_id"],)).fetchone()
    return me_payload(fresh, ctx["csrf"])


def active_admin_count(conn, excluding_id=None):
    sql = "SELECT COUNT(*) FROM staff WHERE role = 'admin' AND is_active = 1"
    params = ()
    if excluding_id is not None:
        sql += " AND staff_id != ?"
        params = (excluding_id,)
    return conn.execute(sql, params).fetchone()[0]


def create_staff(conn, data, ctx):
    username = str(data.get("username") or "").strip()
    if not USERNAME_RE.match(username):
        raise ApiError(400, "Username must be 3-32 characters: letters, numbers, dot, dash or underscore.")
    name = clean_text(data.get("fullName"), "full name", 80)
    role = str(data.get("role") or "")
    if role not in security.ROLE_LABELS:
        raise ApiError(400, "Role must be Administrator or Front Desk Staff.")
    password = data.get("password")
    security.check_password_policy(password, username)
    try:
        cur = conn.execute(
            "INSERT INTO staff (username, full_name, role, password_hash, must_change_password) VALUES (?,?,?,?,1)",
            (username, name, role, security.hash_password(password)),
        )
    except sqlite3.IntegrityError:
        raise ApiError(409, "That username is already taken.")
    audit(conn, ctx["staff"]["username"], "staff_created", "%s (%s)" % (username, role), ctx["ip"])
    return staff_payload(conn.execute("SELECT * FROM staff WHERE staff_id = ?", (cur.lastrowid,)).fetchone())


def update_staff(conn, staff_id, data, ctx):
    target = conn.execute("SELECT * FROM staff WHERE staff_id = ?", (staff_id,)).fetchone()
    if target is None:
        raise ApiError(404, "Staff account not found.")
    name = clean_text(data.get("fullName", target["full_name"]), "full name", 80)
    role = str(data.get("role", target["role"]))
    if role not in security.ROLE_LABELS:
        raise ApiError(400, "Role must be Administrator or Front Desk Staff.")
    is_active = 1 if data.get("isActive", bool(target["is_active"])) else 0

    is_self = staff_id == ctx["staff"]["staff_id"]
    if is_self and (role != target["role"] or not is_active):
        raise ApiError(400, "You cannot change your own role or deactivate your own account.")
    loses_admin = target["role"] == "admin" and target["is_active"] and (role != "admin" or not is_active)
    if loses_admin and active_admin_count(conn, excluding_id=staff_id) == 0:
        raise ApiError(400, "There must always be at least one active administrator.")

    conn.execute("UPDATE staff SET full_name = ?, role = ?, is_active = ? WHERE staff_id = ?",
                 (name, role, is_active, staff_id))
    if role != target["role"] or not is_active:
        security.destroy_staff_sessions(conn, staff_id)       # takes effect immediately
    audit(conn, ctx["staff"]["username"], "staff_updated",
          "%s role=%s active=%d" % (target["username"], role, is_active), ctx["ip"])
    return staff_payload(conn.execute("SELECT * FROM staff WHERE staff_id = ?", (staff_id,)).fetchone())


def reset_staff_password(conn, staff_id, data, ctx):
    target = conn.execute("SELECT * FROM staff WHERE staff_id = ?", (staff_id,)).fetchone()
    if target is None:
        raise ApiError(404, "Staff account not found.")
    if staff_id == ctx["staff"]["staff_id"]:
        raise ApiError(400, "Use 'Change my password' for your own account.")
    password = data.get("password")
    security.check_password_policy(password, target["username"])
    conn.execute("UPDATE staff SET password_hash = ?, must_change_password = 1 WHERE staff_id = ?",
                 (security.hash_password(password), staff_id))
    security.destroy_staff_sessions(conn, staff_id)
    audit(conn, ctx["staff"]["username"], "staff_password_reset", target["username"], ctx["ip"])
    return {"ok": True}


# ---------------------------------------------------------
# Routing (all paths here are /api/admin/...)
# ---------------------------------------------------------
def dispatch(method, path, query, body, conn, ctx):
    """Return (status_code, json_payload)."""
    staff = ctx["staff"]
    sub = path[len("/api/admin"):]            # e.g. "/bookings"
    expire_holds(conn)                        # release rooms of reservations that were never paid

    if sub == "/me" and method == "GET":
        return 200, me_payload(staff, ctx["csrf"])
    if sub == "/password" and method == "POST":
        return 200, change_own_password(conn, body, ctx)

    if sub == "/dashboard" and method == "GET":
        require(staff, "dashboard")
        return 200, dashboard(conn)

    if sub == "/bookings" and method == "GET":
        require(staff, "bookings")
        status = (query.get("status") or ["all"])[0]
        if status not in HISTORY_FILTERS:
            raise ApiError(400, "Invalid status filter.")
        q = (query.get("q") or [""])[0][:100]
        result = [
            b for b in booking_summaries(conn)
            if (status == "all" or b["status"] == status)
            and matches_search([b["id"], b["customer"]["name"], b["customer"]["email"],
                                " ".join(g["name"] for g in b["guests"]), " ".join(b["rooms"])], q)
        ]
        if status == "all":
            result.reverse()                   # history: newest first
        return 200, result

    match = re.fullmatch(r"/bookings/(\d+)/cancel", sub)
    if match and method == "POST":
        require(staff, "cancel")
        return 200, cancel_booking(conn, int(match.group(1)), body, ctx)

    match = re.fullmatch(r"/bookings/(\d+)/(check-in|check-out)", sub)
    if match and method == "POST":
        require(staff, "checkin")
        action = check_in if match.group(2) == "check-in" else check_out
        return 200, action(conn, int(match.group(1)), ctx)

    if sub == "/week-guests" and method == "GET":
        require(staff, "week")
        return 200, week_guests(conn)

    if sub == "/guests" and method == "GET":
        require(staff, "guests")
        return 200, guests_payload(conn, (query.get("q") or [""])[0][:100])

    if sub == "/customers":
        require(staff, "customers")
        if method == "GET":
            return 200, customers_payload(conn, (query.get("q") or [""])[0][:100])
        if method == "POST":
            return 201, create_customer(conn, body, ctx)
    match = re.fullmatch(r"/customers/(\d+)", sub)
    if match and method == "PUT":
        require(staff, "customers")
        return 200, update_customer(conn, int(match.group(1)), body, ctx)

    if sub == "/payments" and method == "GET":
        require(staff, "payments")
        methods = [m["name"] for m in conn.execute("SELECT name FROM payment_methods ORDER BY payment_method_id")]
        return 200, {"payments": payments_payload(conn), "methods": methods, "statuses": list(PAYMENT_STATUSES)}
    match = re.fullmatch(r"/payments/(\d+)", sub)
    if match and method == "PUT":
        require(staff, "payments_edit")
        return 200, update_payment(conn, int(match.group(1)), body, ctx)

    if sub == "/rooms" and method == "GET":
        require(staff, "rooms")
        return 200, rooms_payload(conn)
    match = re.fullmatch(r"/rooms/(\d+)/service", sub)
    if match and method == "POST":
        require(staff, "rooms")
        return 200, set_room_service(conn, int(match.group(1)), body, ctx)

    if sub == "/staff":
        require(staff, "staff")
        if method == "GET":
            rows = conn.execute("SELECT * FROM staff ORDER BY staff_id")
            return 200, [staff_payload(r) for r in rows]
        if method == "POST":
            return 201, create_staff(conn, body, ctx)
    match = re.fullmatch(r"/staff/(\d+)", sub)
    if match and method == "PUT":
        require(staff, "staff")
        return 200, update_staff(conn, int(match.group(1)), body, ctx)
    match = re.fullmatch(r"/staff/(\d+)/password", sub)
    if match and method == "POST":
        require(staff, "staff")
        return 200, reset_staff_password(conn, int(match.group(1)), body, ctx)

    if sub == "/audit" and method == "GET":
        require(staff, "audit")
        limit = min(max(as_int((query.get("limit") or ["100"])[0], "limit"), 1), 300)
        rows = conn.execute("SELECT * FROM audit_log ORDER BY log_id DESC LIMIT ?", (limit,))
        return 200, [{"at": r["at"], "username": r["username"], "action": r["action"],
                      "detail": r["detail"], "ip": r["ip"]} for r in rows]

    raise ApiError(404, "Unknown staff API endpoint.")
