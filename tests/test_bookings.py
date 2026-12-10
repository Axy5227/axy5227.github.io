"""Reservation acceptance and capacity checks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import RestaurantServer, database, initialize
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

