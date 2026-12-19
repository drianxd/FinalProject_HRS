"""Small helpers shared by the public API, the staff API and the database code."""
import re
from datetime import date, datetime

# ---------------------------------------------------------
# BOOKING & PAYMENT RULES - change these numbers to change the rules
# ---------------------------------------------------------
MAX_NIGHTS = 5            # longest stay per booking (for longer, the guest books again from their check-out date)
HOLD_MINUTES = 15         # an unpaid online reservation holds the room this long, then it is released
DEPOSIT_PERCENT = 50      # smallest first payment that confirms a reservation (100 = full payment only)
ONLINE_METHODS = ("GCash", "Maya", "Bank Transfer")      # the only ways guests can pay on the website

# Where guests send their money. REPLACE these placeholders with the lodge's real accounts.
PAYMENT_ACCOUNTS = {
    "GCash": {"accountName": "B&R Mountain Lodge", "accountNumber": "0917 000 0000"},
    "Maya": {"accountName": "B&R Mountain Lodge", "accountNumber": "0918 000 0000"},
    "Bank Transfer": {"bankName": "Sample Bank", "accountName": "B&R Mountain Lodge", "accountNumber": "0000 0000 0000"},
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ApiError(Exception):
    """An error that is safe to show to the person who made the request."""

    def __init__(self, status, message, code=None, headers=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.headers = headers or {}


def booking_ref(booking_id):
    return "BK-%d" % (1000 + booking_id)


def receipt_ref(payment_id):
    return "RC-%05d" % payment_id


def payment_ref(payment_id):
    return "PM-%d" % (500 + payment_id)


def booking_status(check_in, check_out):
    """future / current / archived - always calculated from the dates."""
    today = date.today().isoformat()
    if check_out < today:
        return "archived"
    if check_in > today:
        return "future"
    return "current"


def local_now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def as_int(value, label):
    try:
        if isinstance(value, bool):
            raise ValueError
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(400, "Invalid %s." % label)


def clean_text(value, label, max_len):
    if value is not None and not isinstance(value, str):      # numbers, lists, objects... are not text
        raise ApiError(400, "Please provide the %s." % label)
    text = (value or "").strip()
    if not text:
        raise ApiError(400, "Please provide the %s." % label)
    if len(text) > max_len:
        raise ApiError(400, "The %s is too long (max %d characters)." % (label, max_len))
    return text


def parse_date(value, label):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise ApiError(400, "Invalid %s." % label)


def split_name(full_name_text):
    parts = full_name_text.split()
    if len(parts) == 1:
        return parts[0], ""
    return " ".join(parts[:-1]), parts[-1]


def full_name(row, first="forenames", last="surnames"):
    return ("%s %s" % (row[first], row[last])).strip()


def validate_email(value):
    email = clean_text(value, "email address", 120).lower()
    if not EMAIL_RE.match(email):
        raise ApiError(400, "Please enter a valid email address.")
    return email
