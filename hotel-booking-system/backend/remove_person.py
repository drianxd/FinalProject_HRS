"""
Remove or anonymise a customer or guest in hotel.db.

  python remove_person.py customer 3 anonymize
  python remove_person.py customer 3 delete
  python remove_person.py guest 7 anonymize
  python remove_person.py guest 7 delete        (only works if the guest is in no booking)

STOP THE SERVER FIRST. A dated backup copy of hotel.db is made automatically.

anonymize = name, email, phone, address and birth date are wiped, but the bookings and payments stay
            (so your history and accounts still add up).
delete    = the person AND their bookings AND those bookings' payments are erased for good.
"""
import argparse, datetime, shutil, sqlite3, sys

DB = "hotel.db"

p = argparse.ArgumentParser()
p.add_argument("kind", choices=["customer", "guest"])
p.add_argument("id", type=int)
p.add_argument("mode", choices=["anonymize", "delete"])
a = p.parse_args()

backup = "hotel-backup-%s.db" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
shutil.copy(DB, backup)
print("Backup saved as", backup)

db = sqlite3.connect(DB)
db.execute("PRAGMA foreign_keys = ON")

def anonymize_guests(ids):
    for g in ids:
        db.execute("UPDATE guests SET title='', forenames='Removed', surnames='Guest', dob=NULL, street='', town='',"
                   " county='', postal_code='', contact_phone='' WHERE guest_id=?", (g,))

def delete_guests(ids):
    for g in ids:
        db.execute("DELETE FROM guests WHERE guest_id=?", (g,))

with db:                                              # all-or-nothing
    if a.kind == "guest":
        if db.execute("SELECT 1 FROM guests WHERE guest_id=?", (a.id,)).fetchone() is None:
            sys.exit("No guest with that ID.")
        if a.mode == "anonymize":
            anonymize_guests([a.id]); print("Guest", a.id, "anonymised.")
        else:
            used = db.execute("SELECT COUNT(*) FROM booking_room_guests WHERE guest_id=?", (a.id,)).fetchone()[0]
            if used:
                sys.exit("This guest is on %d booking record(s); deleting would break them. Use 'anonymize'." % used)
            delete_guests([a.id]); print("Guest", a.id, "deleted.")
    else:
        if db.execute("SELECT 1 FROM customers WHERE customer_id=?", (a.id,)).fetchone() is None:
            sys.exit("No customer with that ID.")
        bookings = [r[0] for r in db.execute("SELECT booking_id FROM bookings WHERE customer_id=?", (a.id,))]
        marks = ",".join("?" * len(bookings)) or "NULL"
        # guests who appear ONLY on this customer's bookings (people they booked for)
        mine = [r[0] for r in db.execute("SELECT DISTINCT guest_id FROM booking_room_guests WHERE booking_id IN (%s)" % marks, bookings)]
        exclusive = [g for g in mine if db.execute(
            "SELECT COUNT(*) FROM booking_room_guests WHERE guest_id=? AND booking_id NOT IN (%s)" % marks,
            [g] + bookings).fetchone()[0] == 0]
        if a.mode == "anonymize":
            db.execute("UPDATE customers SET title='', forenames='Removed', surnames='Customer', dob=NULL, street='',"
                       " town='', county='', postal_code='', home_phone='', work_phone='', mobile_phone='',"
                       " email='removed-' || customer_id || '@removed.invalid' WHERE customer_id=?", (a.id,))
            anonymize_guests(exclusive)
            print("Customer %d and %d guest(s) booked only by them anonymised; %d booking(s) kept." % (a.id, len(exclusive), len(bookings)))
        else:
            db.execute("DELETE FROM payments WHERE customer_id=? OR booking_id IN (%s)" % marks, [a.id] + bookings)
            db.execute("DELETE FROM booking_room_guests WHERE booking_id IN (%s)" % marks, bookings)
            db.execute("DELETE FROM bookings WHERE customer_id=?", (a.id,))
            delete_guests(exclusive)
            db.execute("DELETE FROM customers WHERE customer_id=?", (a.id,))
            print("Customer %d deleted with %d booking(s), their payments and %d guest(s)." % (a.id, len(bookings), len(exclusive)))
    bad = db.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise SystemExit("Safety check failed, nothing was changed: %s" % bad)
print("Done.")
