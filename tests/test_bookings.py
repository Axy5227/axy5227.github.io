"""Reservation acceptance and capacity checks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import MENU, RestaurantServer, database, initialize
import allergens
import bookings
import booking_floor
import operations
from operations import LOCAL_ZONE


class BookingTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "booking.sqlite3"
        initialize(self.path)
        with database(self.path) as db:
            db.execute("UPDATE shop_settings SET hours = ?", (json.dumps([["11:00", "22:00"]] * 7),))
            db.execute("UPDATE booking_settings SET seats = 4, max_party = 4")
        clock = patch("bookings.now", return_value=datetime(2026, 12, 10, 10, tzinfo=LOCAL_ZONE))
        clock.start()
        self.addCleanup(clock.stop)
        server = RestaurantServer(("127.0.0.1", 0), self.path, False)
        self.addCleanup(server.server_close)
        self.url = f"http://127.0.0.1:{server.server_port}"
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)

    def place(self, nonce, time="12:00", guests="3", day="2026-12-10"):
        data = urlencode({
            "date": day, "guests": guests, "time": f"{day}T{time}:00+07:00",
            "name": "Booking Guest", "phone": "0912345678", "request_id": f"{nonce:032x}",
        }).encode()
        try:
            return urlopen(Request(self.url + "/book", data=data), timeout=5)
        except HTTPError as error:
            return error

    def test_closing_days_and_pause_block_new_bookings(self):
        with database(self.path) as db:
            db.execute("INSERT INTO special_hours VALUES ('2026-12-10', NULL, NULL)")
        with self.place(1) as response:
            self.assertEqual(response.status, 409)
            self.assertIn("No tables", response.read().decode())
        with database(self.path) as db:
            db.execute("UPDATE booking_settings SET enabled = 0")
        with self.place(2, day="2026-12-11") as response:
            self.assertEqual(response.status, 409)
        with urlopen(self.url + "/admin/bookings", timeout=5) as response:
            self.assertTrue(response.url.endswith("/admin/login"))

    def test_retry_produces_one_private_confirmation(self):
        with self.place(1) as response:
            self.assertEqual(response.status, 200)
            self.assertRegex(response.url, r"/booking-confirmation\?booking=[a-f0-9]{48}$")
            page = response.read().decode()
            self.assertIn("Booking confirmed", page)
            self.assertNotIn("0912345678", page)
            original = response.url
        with self.place(1) as response:
            self.assertEqual(response.url, original)
        with database(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0], 1)

    def test_demo_bookings_fill_a_busy_restaurant_without_double_booking(self):
        with database(self.path) as db:
            db.execute("UPDATE booking_settings SET seats = 24, max_party = 8")
            added = bookings.refresh_demo(db)
            self.assertGreater(added, 150)
            self.assertEqual(bookings.refresh_demo(db), 0)
            rows = db.execute("SELECT * FROM bookings WHERE is_demo = 1 ORDER BY starts_at").fetchall()
            self.assertEqual(len(rows), added)
            self.assertEqual({row["status"] for row in rows if row["ends_at"] <= "2026-12-10T10"},
                             {"completed", "cancelled", "no_show"})
            self.assertIn("confirmed", {row["status"] for row in rows})
            self.assertGreater(len({row["guests"] for row in rows}), 4)
            for index, booking in enumerate(rows):
                tables = set(booking["table_numbers"].split(","))
                self.assertTrue(booking["table_numbers"])
                for other in rows[index+1:]:
                    if other["starts_at"] >= booking["ends_at"]:
                        break
                    self.assertTrue(tables.isdisjoint(other["table_numbers"].split(",")))
            # Seats stay free for guests who book online.
            self.assertTrue(bookings.open_times(db, date(2026, 12, 12), 2, bookings.now(),
                                                operations.settings(db), bookings.settings(db)))
            page = bookings.management_view(db, "csrf", {"date": "2026-12-11", "time": "18:30"})
            self.assertIn('data-state="confirmed"', page)
            self.assertIn('href="#booking-', page)
            self.assertIn('class="floor-furniture"', page)
            self.assertNotIn("demo", page.lower().replace("is_demo", ""))

    def test_demo_allergens_do_not_count_as_kitchen_approvals(self):
        with database(self.path) as db:
            allergens.seed_demo(db, MENU)
            real = allergens.load(db)
            samples = allergens.demo_reviews(db, real)
            dish = MENU["margherita"]
            self.assertEqual(allergens.own_recipe(dish, real), (set(), False))
            self.assertEqual(allergens.own_recipe(dish, samples), ({"Wheat", "Milk"}, True))
            page = allergens.admin_view(db, MENU, "csrf", "margherita", demo=True)
            self.assertIn("Simulated review", page)
            self.assertIn("Awaiting kitchen approval", page)
            self.assertNotIn("Simulated review", allergens.admin_view(db, MENU, "csrf", "margherita"))

    def test_staff_move_checks_the_whole_interval_and_capacity(self):
        at = datetime(2026, 12, 10, 12, tzinfo=LOCAL_ZONE)
        with database(self.path) as db:
            token = bookings.insert_booking(db, "move-source", at, 4, "Test group", "", (2,))
            bookings.insert_booking(db, "move-overlap", at.replace(minute=30), 4, "Later group", "", (3,))
            bookings.insert_booking(db, "move-next", at.replace(hour=13, minute=30), 4, "Next group", "", (5,))
            source = db.execute("SELECT * FROM bookings WHERE token = ?", (token,)).fetchone()
            move = {"reference": source["reference"], "assigned": "2"}
            targets = booking_floor.move_targets(db, source)
            self.assertEqual(targets[1], ((), "Too small"))
            self.assertEqual(targets[3], ((), "Unavailable for this period"))
            self.assertEqual(targets[5], ((5,), ""))
            for table in ("1", "3"):
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    bookings.move_booking(db, {**move, "tables": table})
            bookings.move_booking(db, {**move, "tables": "5"})
            with self.assertRaisesRegex(ValueError, "changed"):
                bookings.move_booking(db, {**move, "tables": "6"})
            changed = db.execute("SELECT * FROM bookings WHERE token = ?", (token,)).fetchone()
            self.assertEqual(changed["table_numbers"], "5")
            self.assertEqual(changed["starts_at"], source["starts_at"])
            self.assertEqual(changed["ends_at"], source["ends_at"])

    def test_staff_can_move_a_large_booking_to_a_connected_group(self):
        at = datetime(2026, 12, 10, 18, tzinfo=LOCAL_ZONE)
        with database(self.path) as db:
            token = bookings.insert_booking(db, "move-large", at, 10, "Large group", "", (3, 6))
            row = db.execute("SELECT * FROM bookings WHERE token = ?", (token,)).fetchone()
            group, _ = booking_floor.move_targets(db, row)[1]
            self.assertIn(1, group)
            self.assertTrue(booking_floor.connected(group))
            self.assertGreaterEqual(sum(booking_floor.SEATS[number] for number in group), row["guests"])
            value = ",".join(map(str, group))
            bookings.move_booking(db, {"reference": row["reference"], "assigned": "3,6", "tables": value})
            self.assertEqual(db.execute("SELECT table_numbers FROM bookings WHERE token = ?", (token,)).fetchone()[0], value)

    def test_capacity_covers_overlapping_times_and_releases_cancelled_bookings(self):
        def submit(values):
            with self.place(*values) as response:
                return response.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(submit, [(1, "12:00"), (2, "12:30")])), [200, 409])
        with self.place(3, time="14:00") as response:
            self.assertEqual(response.status, 200)
        with database(self.path) as db:
            db.execute("UPDATE bookings SET status = 'cancelled' WHERE starts_at < '2026-12-10T14:00'")
        with self.place(4, time="12:00") as response:
            self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main()

