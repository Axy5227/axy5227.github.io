"""Personal details are removed from old orders and bookings, and unused accounts are deleted."""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from app import database, initialize
import club
import migrations
import retention


class RetentionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "retention.sqlite3"
        initialize(self.path)

    def test_orders_and_bookings_older_than_a_year_lose_their_personal_details(self):
        instant = datetime(2027, 6, 1, 12, tzinfo=timezone.utc)
        with database(self.path) as db:
            db.executemany("""INSERT INTO orders (reference, request_id, name, phone, note, items, total, payment,
                              status, receipt_token, created, delivery_address, fulfilment, request_hash)
                              VALUES (?, ?, 'Guest', '0901234567', 'No nuts', '[{"id": "margherita"}]', 139000,
                                      'card', 'completed', ?, ?, ?, ?, 'hash')""", [
                ("OLD", "q-old", "a" * 48, "2026-05-31 23:00:00", "1 Old Street", "delivery"),
                ("NEW", "q-new", "b" * 48, "2026-06-01 09:00:00", "", "pickup"),
            ])
            db.executemany("""INSERT INTO bookings (reference, token, request_id, starts_at, ends_at, guests, name,
                              phone, note, status) VALUES (?, ?, ?, ?, ?, 2, 'Guest', '0901234567', 'Window', 'completed')""", [
                ("BOLD", "t-old", "r-old", "2026-05-30T18:00:00+07:00", "2026-05-30T19:30:00+07:00"),
                ("BNEW", "t-new", "r-new", "2026-06-02T18:00:00+07:00", "2026-06-02T19:30:00+07:00"),
            ])
            self.assertEqual(retention.purge(db, instant), (1, 1))
            self.assertEqual(retention.purge(db, instant), (0, 0))
            orders = {row["reference"]: row for row in db.execute("SELECT * FROM orders")}
            booked = {row["reference"]: row for row in db.execute("SELECT * FROM bookings")}
        old = orders["OLD"]
        self.assertEqual((old["name"], old["phone"], old["note"], old["delivery_address"], old["request_hash"]),
                         ("", "", "", None, None))
        self.assertEqual((old["total"], old["items"], old["status"]), (139000, '[{"id": "margherita"}]', "completed"))
        self.assertEqual(orders["NEW"]["name"], "Guest")
        self.assertEqual((booked["BOLD"]["name"], booked["BOLD"]["phone"], booked["BOLD"]["note"]), ("", "", ""))
        self.assertEqual(booked["BOLD"]["guests"], 2)
        self.assertEqual(booked["BNEW"]["phone"], "0901234567")

    def test_accounts_outside_the_demo_are_deleted_after_two_years_without_use(self):
        instant = int(time.time())
        with database(self.path) as db:
            db.executemany("""INSERT INTO customers (email, email_key, name, salt, digest, last_seen)
                              VALUES (?, ?, 'Guest', x'00', x'00', ?)""", [
                ("old@example.com", "old", instant - club.ACCOUNT_RETENTION_SECONDS - 60),
                ("recent@example.com", "recent", instant - club.INACTIVE_SECONDS - 60),
            ])
            club.purge(db)
            self.assertEqual([row[0] for row in db.execute("SELECT email_key FROM customers")], ["recent"])

    def test_checks_cover_every_status_the_app_uses(self):
        import app
        import bookings
        checks = {name: definition for _, name, definition in migrations.CHECKS}
        for status in app.STATUS:
            self.assertIn(repr(status), checks["orders_status_check"])
        for status in bookings.STATES:
            self.assertIn(repr(status), checks["bookings_status_check"])
        for method in app.DEMO_METHODS | {"card", "cash", "online"}:
            self.assertIn(repr(method), checks["orders_payment_check"])


if __name__ == "__main__":
    unittest.main()
