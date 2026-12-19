"""
PUBLIC API - safe for anyone to call.

It only contains what the public website needs: rooms, room types, facilities, availability and
the reservation form. It never returns customer, guest, booking or payment records.
(Those live in admin_api.py, behind login, role checks and the localhost-only rule.)
"""
import math
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta

import security
from common import (ApiError, DEPOSIT_PERCENT, HOLD_MINUTES, MAX_NIGHTS, ONLINE_METHODS, PAYMENT_ACCOUNTS,
                    as_int, booking_ref, clean_text, full_name, local_now_text, parse_date, receipt_ref,
                    split_name, validate_email)

EXPIRED_REASON = "Payment not received in time"
REF_RE = re.compile(r"^BK-(\d{1,9})$")
TXN_PREFIX = {"GCash": "GC", "Maya": "MY", "Bank Transfer": "BT"}


def room_statuses(conn, check_in, check_out):
    """room_id -> 'available' | 'booked' | 'unavailable' for the date range [check_in, check_out)."""
    booked = {
        r[0] for r in conn.execute(
            "SELECT DISTINCT brg.room_id FROM booking_room_guests brg"
            " JOIN bookings b ON b.booking_id = brg.booking_id"
            " WHERE b.check_in < ? AND b.check_out > ? AND b.cancelled_at IS NULL",
            (check_out, check_in),
        )
    }
    result = {}
    for r in conn.execute("SELECT room_id, is_available FROM rooms"):
        if not r["is_available"]:
            result[r["room_id"]] = "unavailable"
        elif r["room_id"] in booked:
            result[r["room_id"]] = "booked"
        else:
            result[r["room_id"]] = "available"
    return result


def rooms_payload(conn, check_in, check_out, min_guests=0):
    statuses = room_statuses(conn, check_in, check_out)
    facilities = {}
    for r in conn.execute("SELECT room_id, facility_id FROM room_facilities ORDER BY facility_id"):
        facilities.setdefault(r["room_id"], []).append(r["facility_id"])
    rooms = []
    for r in conn.execute("SELECT * FROM rooms WHERE max_guests >= ? ORDER BY room_number", (min_guests,)):
        rooms.append({
            "id": r["room_id"],
            "number": r["room_number"],
            "roomTypeId": r["room_type_id"],
            "priceBandId": r["price_band_id"],
            "basePrice": r["base_price"],
            "maxGuests": r["max_guests"],
            "floor": r["floor"],
            "notes": r["notes"],
            "facilityIds": facilities.get(r["room_id"], []),
            "status": statuses[r["room_id"]],
        })
    return rooms


def create_booking(conn, data, ip):
    """Public reservation. Returns only a small confirmation - nothing about other people."""
    room_id = as_int(data.get("roomId"), "room")
    name = clean_text(data.get("name"), "full name", 80)
    email = validate_email(data.get("email"))
    check_in = parse_date(data.get("checkIn"), "check-in date")
    check_out = parse_date(data.get("checkOut"), "check-out date")
    guests = as_int(data.get("guests", 1), "number of guests")

    if check_in < date.today():
        raise ApiError(400, "Check-in cannot be in the past.")
    if check_out <= check_in:
        raise ApiError(400, "Check-out must be after check-in.")
    nights = (check_out - check_in).days
    if nights > MAX_NIGHTS:
        raise ApiError(400, "A single booking can be at most %d nights. For a longer stay, book again "
                            "starting on your check-out date." % MAX_NIGHTS)
    if guests < 1 or guests > 20:
        raise ApiError(400, "Number of guests must be between 1 and 20.")

    ci, co = check_in.isoformat(), check_out.isoformat()
    conn.execute("BEGIN IMMEDIATE")     # lock so two people can't grab the same room
    try:
        room = conn.execute("SELECT * FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
        if room is None:
            raise ApiError(404, "Room not found.")
        if not room["is_available"]:
            raise ApiError(409, "Room %s is out of service." % room["room_number"])
        if guests > room["max_guests"]:
            raise ApiError(400, "Room %s sleeps at most %d guest(s)." % (room["room_number"], room["max_guests"]))
        clash = conn.execute(
            "SELECT 1 FROM booking_room_guests brg JOIN bookings b ON b.booking_id = brg.booking_id"
            " WHERE brg.room_id = ? AND b.check_in < ? AND b.check_out > ? AND b.cancelled_at IS NULL LIMIT 1",
            (room_id, co, ci),
        ).fetchone()
        if clash:
            raise ApiError(409, "Room %s is already booked for those dates." % room["room_number"])

        forenames, surnames = split_name(name)
        existing = conn.execute("SELECT customer_id FROM customers WHERE email = ?", (email,)).fetchone()
        if existing:
            customer_id = existing["customer_id"]       # existing details are never overwritten
        else:
            customer_id = conn.execute(
                "INSERT INTO customers (forenames, surnames, email) VALUES (?,?,?)",
                (forenames, surnames, email),
            ).lastrowid
        guest_id = conn.execute(
            "INSERT INTO guests (forenames, surnames) VALUES (?,?)", (forenames, surnames)
        ).lastrowid

        total = nights * room["base_price"]      # price always calculated here, never trusted from the browser
        hold_until = (datetime.now() + timedelta(minutes=HOLD_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
        # The reservation is NOT confirmed yet: it holds the room until the guest pays (see pay_booking).
        booking_id = conn.execute(
            "INSERT INTO bookings (customer_id, check_in, check_out, guest_count, total_due, hold_expires_at)"
            " VALUES (?,?,?,?,?,?)",
            (customer_id, ci, co, guests, total, hold_until),
        ).lastrowid
        conn.execute(
            "INSERT INTO booking_room_guests (booking_id, room_id, guest_id) VALUES (?,?,?)",
            (booking_id, room_id, guest_id),
        )
        security.audit(conn, None, "booking_created_public",
                       "%s room %s (awaiting payment)" % (booking_ref(booking_id), room["room_number"]), ip)
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise

    return booking_info(conn, load_booking(conn, booking_id))


# ---------------------------------------------------------
# Payment, confirmation and receipts
# ---------------------------------------------------------
BOOKING_SELECT = (
    "SELECT b.*, c.email AS c_email, c.forenames AS c_first, c.surnames AS c_last"
    " FROM bookings b JOIN customers c ON c.customer_id = b.customer_id"
)


def load_booking(conn, booking_id):
    return conn.execute(BOOKING_SELECT + " WHERE b.booking_id = ?", (booking_id,)).fetchone()


def find_booking(conn, data):
    """A guest proves it is their booking with the reference AND the email used for it."""
    ref = str(data.get("reference") or "").strip().upper()
    email = str(data.get("email") or "").strip().lower()
    match = REF_RE.match(ref)
    row = None
    if match and email:
        row = conn.execute(BOOKING_SELECT + " WHERE b.booking_id = ? AND lower(c.email) = ?",
                           (int(match.group(1)) - 1000, email)).fetchone()
    if row is None:
        raise ApiError(404, "We could not find a booking with that reference and email.")
    return row


def expire_holds(conn):
    """Release rooms whose unpaid reservation ran out of time (the booking is kept, marked as cancelled)."""
    now = local_now_text()
    due = conn.execute(
        "SELECT booking_id FROM bookings WHERE confirmed_at IS NULL AND cancelled_at IS NULL"
        " AND hold_expires_at IS NOT NULL AND hold_expires_at < ?", (now,)
    ).fetchall()
    for r in due:
        cur = conn.execute(
            "UPDATE bookings SET cancelled_at = ?, cancelled_by = 'system', cancel_reason = ?"
            " WHERE booking_id = ? AND confirmed_at IS NULL AND cancelled_at IS NULL",
            (now, EXPIRED_REASON, r["booking_id"]),
        )
        if cur.rowcount:
            security.audit(conn, None, "booking_expired", "%s: payment not received in time" % booking_ref(r["booking_id"]))


def amount_paid(conn, booking_id):
    return conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE booking_id = ? AND status IN ('Paid', 'Partial')",
        (booking_id,),
    ).fetchone()[0]


def deposit_amount(total):
    return min(float(total), float(math.ceil(total * DEPOSIT_PERCENT / 100.0)))


def payment_methods_payload():
    return [dict(PAYMENT_ACCOUNTS[name], name=name) for name in ONLINE_METHODS]


def policies_payload():
    return {"maxNights": MAX_NIGHTS, "holdMinutes": HOLD_MINUTES, "depositPercent": DEPOSIT_PERCENT,
            "methods": payment_methods_payload()}


def booking_info(conn, row):
    """Everything the guest may see about ONE booking they have proven is theirs."""
    bid = row["booking_id"]
    rooms = conn.execute(
        "SELECT DISTINCT r.room_number, t.name AS type_name FROM booking_room_guests brg"
        " JOIN rooms r ON r.room_id = brg.room_id JOIN room_types t ON t.room_type_id = r.room_type_id"
        " WHERE brg.booking_id = ? ORDER BY r.room_number", (bid,),
    ).fetchall()
    total = row["total_due"]
    paid = amount_paid(conn, bid)
    nights = (date.fromisoformat(row["check_out"]) - date.fromisoformat(row["check_in"])).days
    today = date.today().isoformat()
    if row["cancelled_at"]:
        status = "expired" if row["cancel_reason"] == EXPIRED_REASON else "cancelled"
    elif not row["confirmed_at"]:
        status = "awaiting_payment"
    elif row["checked_out_at"] or row["check_out"] <= today:
        status = "completed"
    elif row["checked_in_at"]:
        status = "checked_in"
    else:
        status = "confirmed"

    info = {
        "reference": booking_ref(bid),
        "status": status,
        "customerName": full_name(row, "c_first", "c_last"),
        "email": row["c_email"],
        "roomNumber": ", ".join(r["room_number"] for r in rooms),
        "roomType": rooms[0]["type_name"] if rooms else "",
        "checkIn": row["check_in"],
        "checkOut": row["check_out"],
        "nights": nights,
        "guests": row["guest_count"],
        "total": total,
        "paid": paid,
        "balance": max(total - paid, 0),
        "minDeposit": deposit_amount(total),
        "holdExpiresAt": row["hold_expires_at"] if status == "awaiting_payment" else None,
        "holdSecondsLeft": (max(0, int((datetime.strptime(row["hold_expires_at"], "%Y-%m-%d %H:%M:%S") - datetime.now()).total_seconds()))
                            if status == "awaiting_payment" and row["hold_expires_at"] else 0),
        "holdMinutes": HOLD_MINUTES,
        "maxNights": MAX_NIGHTS,
        "methods": payment_methods_payload(),
    }

    receipts, running = [], 0.0
    for p in conn.execute(
        "SELECT p.*, m.name AS method FROM payments p JOIN payment_methods m ON m.payment_method_id = p.payment_method_id"
        " WHERE p.booking_id = ? AND p.status IN ('Paid', 'Partial') ORDER BY p.payment_id", (bid,)
    ):
        running += p["amount"]
        txn = re.search(r"Txn (\S+)", p["comments"] or "")
        receipts.append({
            "receiptNo": receipt_ref(p["payment_id"]),
            "bookingRef": info["reference"],
            "customerName": info["customerName"],
            "email": info["email"],
            "roomNumber": info["roomNumber"],
            "roomType": info["roomType"],
            "checkIn": info["checkIn"],
            "checkOut": info["checkOut"],
            "nights": nights,
            "guests": info["guests"],
            "total": total,
            "amount": p["amount"],
            "method": p["method"],
            "transactionId": txn.group(1) if txn else "",
            "issuedAt": p["paid_on"] or "",
            "totalPaid": running,
            "balance": max(total - running, 0),
            "status": "Paid" if running >= total - 0.005 else "Partial",
        })
    info["receipts"] = receipts
    return info


def pay_booking(conn, data, ip):
    """Online payment. DEMO: this stands in for a payment gateway (GCash / Maya / bank) - the money is
    assumed received when the guest confirms. To go live, call the gateway here and only continue when it says 'paid'."""
    option = str(data.get("option") or "")
    method = str(data.get("method") or "")
    if method not in ONLINE_METHODS:
        raise ApiError(400, "Please choose how you are paying: %s." % ", ".join(ONLINE_METHODS))
    if option not in ("full", "deposit", "balance"):
        raise ApiError(400, "Please choose how much you want to pay.")

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = find_booking(conn, data)
        bid = row["booking_id"]
        total = row["total_due"]
        paid = amount_paid(conn, bid)
        now = local_now_text()
        today = date.today().isoformat()
        if row["cancelled_at"]:
            if row["cancel_reason"] == EXPIRED_REASON:
                raise ApiError(409, "This reservation expired because payment was not received in time. Please book again.")
            raise ApiError(409, "This booking was cancelled.")

        first_payment = not row["confirmed_at"]
        if first_payment:
            if row["hold_expires_at"] and row["hold_expires_at"] < now:
                raise ApiError(409, "This reservation expired because payment was not received in time. Please book again.")
            if option == "full":
                amount = float(total)
            elif option == "deposit":
                amount = deposit_amount(total)
            else:
                raise ApiError(400, "Please pay the full amount or the deposit first.")
        else:
            if option != "balance":
                raise ApiError(409, "This booking is already confirmed. You can pay the remaining balance.")
            if total - paid <= 0.005:
                raise ApiError(409, "This booking is already fully paid.")
            if row["checked_out_at"] or row["check_out"] < today:
                raise ApiError(409, "This stay has already ended.")
            amount = round(total - paid, 2)

        status = "Paid" if paid + amount >= total - 0.005 else "Partial"
        txn = TXN_PREFIX[method] + "".join(str(secrets.randbelow(10)) for _ in range(10))
        method_id = conn.execute("SELECT payment_method_id FROM payment_methods WHERE name = ?", (method,)).fetchone()
        if method_id is None:
            raise ApiError(500, "Payment method is not set up on the server.")
        payment_id = conn.execute(
            "INSERT INTO payments (booking_id, customer_id, payment_method_id, amount, paid_on, status, comments)"
            " VALUES (?,?,?,?,?,?,?)",
            (bid, row["customer_id"], method_id[0], amount, today, status, "Online payment \u00B7 Txn %s" % txn),
        ).lastrowid
        if first_payment:
            conn.execute("UPDATE bookings SET confirmed_at = ?, hold_expires_at = NULL WHERE booking_id = ?", (now, bid))
        security.audit(conn, None, "payment_received_online",
                       "%s %s PHP %.2f via %s (%s)" % (booking_ref(bid), receipt_ref(payment_id), amount, method, status), ip)
        if first_payment:
            security.audit(conn, None, "booking_confirmed", "%s confirmed after payment" % booking_ref(bid), ip)
        # DEMO: the receipt is shown on screen and "sent" to the guest's email. No real email leaves the server;
        # to send real emails, call an email service here.
        security.audit(conn, None, "receipt_issued", "%s for %s (email copy is simulated)" % (receipt_ref(payment_id), booking_ref(bid)), ip)
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise

    info = booking_info(conn, load_booking(conn, bid))
    receipt = info["receipts"][-1]
    receipt["issuedAt"] = now
    receipt["emailedTo"] = info["email"]
    return {"receipt": receipt, "booking": info}


def dispatch(method, path, query, body, conn, ip):
    """Return (status_code, json_payload). Anything not listed here does not exist publicly."""
    if path != "/api/health":
        expire_holds(conn)                 # release rooms of reservations that were never paid
    if method == "GET":
        if path == "/api/health":
            return 200, {"status": "ok"}

        if path == "/api/rooms":
            today = date.today()
            return 200, rooms_payload(conn, today.isoformat(), (today + timedelta(days=1)).isoformat())

        if path == "/api/room-types":
            rows = conn.execute(
                "SELECT t.*, (SELECT MIN(base_price) FROM rooms r WHERE r.room_type_id = t.room_type_id) AS starting_price"
                " FROM room_types t ORDER BY t.room_type_id"
            )
            return 200, [{
                "id": t["room_type_id"], "name": t["name"], "description": t["description"],
                "maxOccupancy": t["max_occupancy"], "startingPrice": t["starting_price"] or 0,
            } for t in rows]

        if path == "/api/policies":
            return 200, policies_payload()

        if path == "/api/price-bands":
            rows = conn.execute("SELECT * FROM price_bands ORDER BY price_band_id")
            return 200, [{"id": b["price_band_id"], "name": b["name"], "multiplier": b["multiplier"]} for b in rows]

        if path == "/api/facilities":
            rows = conn.execute("SELECT * FROM facilities ORDER BY facility_id")
            return 200, [{"id": f["facility_id"], "name": f["name"], "icon": f["icon"]} for f in rows]

        if path == "/api/availability":
            check_in = parse_date((query.get("check_in") or [""])[0], "check-in date")
            check_out = parse_date((query.get("check_out") or [""])[0], "check-out date")
            guests = as_int((query.get("guests") or ["1"])[0], "number of guests")
            if check_out <= check_in:
                raise ApiError(400, "Check-out must be after check-in.")
            return 200, {
                "checkIn": check_in.isoformat(),
                "checkOut": check_out.isoformat(),
                "nights": (check_out - check_in).days,
                "rooms": rooms_payload(conn, check_in.isoformat(), check_out.isoformat(), max(guests, 0)),
            }

    if method == "POST" and path == "/api/bookings":
        security.booking_limiter.hit(ip)
        return 201, create_booking(conn, body, ip)

    if method == "POST" and path == "/api/bookings/lookup":
        security.lookup_limiter.hit(ip)
        return 200, booking_info(conn, find_booking(conn, body))

    if method == "POST" and path == "/api/bookings/pay":
        security.pay_limiter.hit(ip)
        return 200, pay_booking(conn, body, ip)

    if path in ("/api/health", "/api/policies", "/api/bookings/lookup", "/api/bookings/pay", "/api/rooms", "/api/room-types", "/api/price-bands",
                "/api/facilities", "/api/availability", "/api/bookings"):
        raise ApiError(405, "Method not allowed.")
    raise ApiError(404, "Not found.")
