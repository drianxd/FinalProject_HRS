"""
Clear all customer / guest / booking / payment data from hotel.db - to start fresh.

KEPT:    rooms, room types, prices, facilities, payment methods, staff accounts and passwords.
ERASED:  customers, guests, bookings, which guest was in which room, and payments.
         (Optionally also the Activity log - the script asks you.)

Easiest way to run it:  double-click  clear-guest-data.bat  (Windows)  or  ./clear-guest-data.sh  (Mac/Linux)

You must STOP THE SERVER first. A dated backup copy of hotel.db is saved automatically before anything is erased.
"""
import datetime
import shutil
import socket
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "hotel.db"


def server_running(port=8000):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def main():
    if not DB.exists():
        sys.exit("Could not find hotel.db in %s" % HERE)
    if server_running():
        sys.exit("The website server looks like it is still running.\n"
                 "Close its window (or press Ctrl+C in it), then run this again.")

    db = sqlite3.connect(str(DB))
    count = lambda table: db.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
    print("\nThis will PERMANENTLY ERASE:")
    print("  %d customers, %d guests, %d bookings, %d payments" %
          (count("customers"), count("guests"), count("bookings"), count("payments")))
    print("Rooms, prices, facilities and staff accounts are kept.")
    print("A backup copy of hotel.db is made first.\n")

    clear_log = input("Also clear the Activity log? (yes / no): ").strip().lower() == "yes"
    if input("Type DELETE (in capitals) to continue, anything else cancels: ").strip() != "DELETE":
        sys.exit("Cancelled. Nothing was changed.")

    backup = HERE / ("hotel-backup-%s.db" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy(str(DB), str(backup))
    print("\nBackup saved as", backup.name)

    db.execute("PRAGMA foreign_keys = ON")
    tables = ["payments", "booking_room_guests", "bookings", "guests", "customers"]
    if clear_log:
        tables.append("audit_log")
    with db:                                           # all-or-nothing
        for table in tables:
            db.execute("DELETE FROM %s" % table)
        # numbering (customer IDs, booking references...) starts again from 1
        db.execute("DELETE FROM sqlite_sequence WHERE name IN (%s)" % ",".join("?" * len(tables)), tables)
        bad = db.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise SystemExit("Safety check failed, nothing was changed: %s" % bad)
    db.execute("VACUUM")                               # also removes the old data from the file itself
    db.close()
    print("Done. All customer, guest, booking and payment data has been erased.")
    print("You can start the server again now.")


if __name__ == "__main__":
    main()
