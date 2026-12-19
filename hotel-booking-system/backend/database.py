"""Database connection, first-time setup (sample data) and upgrades of older databases."""
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "hotel.db"
SCHEMA_PATH = BASE / "schema.sql"


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None          # we control transactions ourselves
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def offset_date(days):
    return (date.today() + timedelta(days=days)).isoformat()


def seed(conn):
    """Sample data. Dates are relative to today so the demo always looks alive."""
    conn.execute("BEGIN")

    conn.executemany(
        "INSERT INTO room_types (room_type_id, name, description, max_occupancy) VALUES (?,?,?,?)",
        [
            (1, "Single Room", "A cosy room built for the solo traveller who still wants a little comfort.", 1),
            (2, "Double Room", "One generous bed, warm tones, and enough space for two to settle in.", 2),
            (3, "Twin Room", "Two separate beds, ideal for friends or colleagues travelling together.", 2),
            (4, "Deluxe Room", "Extra square footage, garden views, and upgraded in-room finishes.", 3),
            (5, "Family Room", "Connecting sleeping areas built around families and small groups.", 5),
            (6, "Suite", "A separate living area, premium furnishings, and our quietest corners.", 4),
        ],
    )
    conn.executemany(
        "INSERT INTO price_bands (price_band_id, name, multiplier) VALUES (?,?,?)",
        [(1, "Standard", 1.0), (2, "Premium", 1.15), (3, "Peak Season", 1.3)],
    )
    conn.executemany(
        "INSERT INTO facilities (facility_id, name, icon) VALUES (?,?,?)",
        [
            (1, "Wi-Fi", "\U0001F4F6"), (2, "Air Conditioning", "\u2744\uFE0F"),
            (3, "Smart TV", "\U0001F4FA"), (4, "Mini-bar", "\U0001F377"),
            (5, "Private Bathroom", "\U0001F6BF"), (6, "Bathtub", "\U0001F6C1"),
            (7, "Balcony", "\U0001F307"), (8, "Room Service", "\U0001F6CE\uFE0F"),
            (9, "Refrigerator", "\U0001F9CA"), (10, "Workspace", "\U0001F4BB"),
        ],
    )

    # (room_id, number, type, band, price, max_guests, facility ids, is_available)
    rooms = [
        (101, "101", 1, 1, 1800, 1, [1, 2, 5], 1),
        (102, "102", 1, 1, 1800, 1, [1, 2, 5, 9], 1),
        (201, "201", 2, 2, 2400, 2, [1, 2, 3, 5], 1),
        (202, "202", 2, 1, 2400, 2, [1, 2, 3, 5, 9], 1),
        (301, "301", 3, 2, 2500, 2, [1, 2, 3, 5, 10], 1),
        (302, "302", 3, 1, 2400, 2, [1, 2, 3, 5], 0),   # out of service
        (205, "205", 4, 2, 3200, 3, [1, 2, 3, 4, 5, 7], 1),
        (206, "206", 4, 2, 3200, 3, [1, 2, 3, 4, 5], 1),
        (210, "210", 4, 3, 3600, 3, [1, 2, 3, 4, 5, 6, 7], 1),
        (401, "401", 5, 2, 4200, 5, [1, 2, 3, 4, 5, 9], 1),
        (402, "402", 5, 1, 4000, 5, [1, 2, 3, 5, 9], 1),
        (501, "501", 6, 3, 6800, 4, [1, 2, 3, 4, 5, 6, 7, 8, 10], 1),
        (502, "502", 6, 2, 6500, 4, [1, 2, 3, 4, 5, 6, 8], 1),
    ]
    price_of = {}
    for room_id, number, type_id, band_id, price, max_guests, facs, is_available in rooms:
        conn.execute(
            "INSERT INTO rooms (room_id, room_number, room_type_id, price_band_id, base_price,"
            " max_guests, floor, is_available) VALUES (?,?,?,?,?,?,?,?)",
            (room_id, number, type_id, band_id, price, max_guests, number[0], is_available),
        )
        conn.executemany(
            "INSERT INTO room_facilities (room_id, facility_id) VALUES (?,?)",
            [(room_id, f) for f in facs],
        )
        price_of[room_id] = price

    customers = [
        (1, "John", "Smith", "john.smith@mail.com", "+63 917 555 0101"),
        (2, "Amara", "Reyes", "amara.reyes@mail.com", "+63 917 555 0142"),
        (3, "Michael", "Tan", "michael.tan@mail.com", "+63 917 555 0193"),
        (4, "Grace", "Villanueva", "grace.v@mail.com", "+63 917 555 0207"),
        (5, "Diego", "Santos", "diego.santos@mail.com", "+63 917 555 0288"),
    ]
    conn.executemany(
        "INSERT INTO customers (customer_id, forenames, surnames, email, mobile_phone) VALUES (?,?,?,?,?)",
        customers,
    )

    guests = [
        (1, "John", "Smith", "+63 917 555 0101"),
        (2, "Maria", "Smith", "+63 917 555 0102"),
        (3, "Amara", "Reyes", "+63 917 555 0142"),
        (4, "Michael", "Tan", "+63 917 555 0193"),
        (5, "Grace", "Villanueva", "+63 917 555 0207"),
        (6, "Peter", "Villanueva", "+63 917 555 0208"),
        (7, "Anna", "Villanueva", "+63 917 555 0209"),
        (8, "Diego", "Santos", "+63 917 555 0288"),
        (9, "Elena", "Cruz", "+63 917 555 0311"),
        (10, "Rico", "Fernandez", "+63 917 555 0345"),
    ]
    conn.executemany(
        "INSERT INTO guests (guest_id, forenames, surnames, contact_phone) VALUES (?,?,?,?)", guests
    )

    conn.executemany(
        "INSERT INTO payment_methods (payment_method_id, name) VALUES (?,?)",
        [(1, "Credit Card"), (2, "GCash"), (3, "Bank Transfer"), (4, "Cash"), (5, "Pay on Arrival")],
    )

    # customer, guests, rooms, check-in, check-out, booked (day offsets),
    # payment: (method id, status, paid-on offset or None, share of total)
    bookings = [
        (-70, 5, [8], [502], -60, -55, (1, "Paid", -69, 1.0)),
        (-55, 3, [4], [202], -40, -36, (3, "Paid", -54, 1.0)),
        (-40, 2, [10], [101], -25, -22, (4, "Refunded", -39, 1.0)),
        (-20, 3, [4], [401], 1, 6, (3, "Paid", -19, 1.0)),
        (-18, 5, [8], [501], -2, 3, (1, "Paid", -17, 1.0)),
        (-15, 4, [5, 6, 7], [402], -1, 2, (1, "Partial", -14, 0.5)),
        (-10, 1, [1, 2], [205, 206], 5, 8, (1, "Paid", -9, 1.0)),
        (-9, 1, [9], [301], 0, 4, (2, "Paid", -8, 1.0)),
        (-3, 2, [3], [201], 12, 15, (2, "Pending", None, 1.0)),
    ]
    for booked, cust, guest_ids, room_ids, ci, co, pay in bookings:
        nights = co - ci
        total = nights * sum(price_of[r] for r in room_ids)
        checked_in = offset_date(ci) + " 14:00:00" if ci < 0 else None     # already arrived
        checked_out = offset_date(co) + " 11:00:00" if co < 0 else None    # already left
        cur = conn.execute(
            "INSERT INTO bookings (customer_id, booked_at, check_in, check_out, guest_count, total_due,"
            " checked_in_at, checked_out_at) VALUES (?,?,?,?,?,?,?,?)",
            (cust, offset_date(booked) + " 10:00:00", offset_date(ci), offset_date(co), len(guest_ids), total,
             checked_in, checked_out),
        )
        booking_id = cur.lastrowid
        # every room and every guest appears at least once in the link table
        for i in range(max(len(room_ids), len(guest_ids))):
            conn.execute(
                "INSERT OR IGNORE INTO booking_room_guests (booking_id, room_id, guest_id) VALUES (?,?,?)",
                (booking_id, room_ids[i % len(room_ids)], guest_ids[i % len(guest_ids)]),
            )
        method_id, status, paid_offset, share = pay
        conn.execute(
            "INSERT INTO payments (booking_id, customer_id, payment_method_id, amount, paid_on, status)"
            " VALUES (?,?,?,?,?,?)",
            (booking_id, cust, method_id, round(total * share),
             offset_date(paid_offset) if paid_offset is not None else None, status),
        )

    conn.execute("COMMIT")


def migrate(conn):
    """Bring an older hotel.db up to date WITHOUT touching any existing records."""
    booking_columns = {row["name"] for row in conn.execute("PRAGMA table_info(bookings)")}
    for column in ("checked_in_at", "checked_out_at", "cancelled_at", "cancelled_by", "cancel_reason",
                   "confirmed_at", "hold_expires_at"):
        if column not in booking_columns:
            conn.execute("ALTER TABLE bookings ADD COLUMN %s TEXT" % column)   # fixed names, no user input


def upgrade_data(conn):
    """Safe to run on every start. Adds the online payment methods and confirms bookings made before online payment existed."""
    conn.execute("INSERT OR IGNORE INTO payment_methods (name) VALUES ('Maya')")
    # bookings created before this feature (or the sample bookings) have no hold time: treat them as confirmed
    conn.execute("UPDATE bookings SET confirmed_at = booked_at WHERE confirmed_at IS NULL AND hold_expires_at IS NULL")


def init_db(reset=False):
    if reset and DB_PATH.exists():
        DB_PATH.unlink()
    with closing(connect()) as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))   # only creates what is missing
        migrate(conn)
        if conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0] == 0:
            seed(conn)
            print("Created hotel.db with sample data.")
        upgrade_data(conn)
