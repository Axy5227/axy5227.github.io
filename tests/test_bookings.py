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
import location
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
            db.execute("UPDATE booking_settings SET seats = 88, max_party = 8")
            added = bookings.refresh_demo(db)
            self.assertGreater(added, 150)
            self.assertEqual(bookings.refresh_demo(db), 0)
            rows = db.execute("SELECT * FROM booking_details WHERE is_demo = 1 ORDER BY starts_at").fetchall()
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
            db.execute("INSERT INTO demo_allergen_reviews VALUES (?, ?, ?, ?)", (
                "margherita", "", '["Wheat", "Milk"]', allergens.base_fingerprint(MENU["margherita"])))
            real = allergens.load(db)
            samples = allergens.demo_reviews(db, real)
            dish = MENU["margherita"]
            self.assertEqual(allergens.own_recipe(dish, real), (set(), False))
            self.assertEqual(allergens.own_recipe(dish, samples), ({"Wheat", "Milk"}, True))
            page = allergens.admin_view(db, "csrf", "margherita", demo=True)
            self.assertIn("Simulated review", page)
            self.assertIn("Awaiting kitchen approval", page)
            self.assertNotIn("/admin/allergens/demo", page)
            self.assertNotIn("Simulated review", allergens.admin_view(db, "csrf", "margherita"))

    def test_staff_move_checks_the_whole_interval_and_capacity(self):
        at = datetime(2026, 12, 10, 12, tzinfo=LOCAL_ZONE)
        with database(self.path) as db:
            token = bookings.insert_booking(db, "move-source", at, 4, "Test group", "", (8,))
            bookings.insert_booking(db, "move-overlap", at.replace(minute=30), 4, "Later group", "", (9,))
            bookings.insert_booking(db, "move-next", at.replace(hour=13, minute=30), 4, "Next group", "", (10,))
            source = db.execute("SELECT * FROM booking_details WHERE token = ?", (token,)).fetchone()
            move = {"reference": source["reference"], "assigned": "8"}
            targets = booking_floor.move_targets(db, source)
            self.assertEqual(targets[12], ((), "Too small"))
            self.assertEqual(targets[9], ((), "Booked from 12:30"))
            self.assertEqual(targets[10], ((10,), ""))
            for table in ("12", "9"):
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    bookings.move_booking(db, {**move, "tables": table})
            bookings.move_booking(db, {**move, "tables": "10"})
            with self.assertRaisesRegex(ValueError, "changed"):
                bookings.move_booking(db, {**move, "tables": "11"})
            changed = db.execute("SELECT * FROM booking_details WHERE token = ?", (token,)).fetchone()
            self.assertEqual(changed["table_numbers"], "10")
            self.assertEqual(changed["starts_at"], source["starts_at"])
            self.assertEqual(changed["ends_at"], source["ends_at"])

    def test_floor_plan_shows_the_guest_name_on_each_booked_table(self):
        at = datetime(2026, 12, 10, 12, tzinfo=LOCAL_ZONE)
        with database(self.path) as db:
            bookings.insert_booking(db, "floor-name", at, 2, "Lan <Nguyen> Thi Mai", "", (8,))
            rows = db.execute("SELECT * FROM booking_details").fetchall()
        plan = booking_floor.view(rows, at.replace(minute=15), set(), True)
        tile = plan[plan.index('data-table="8"'):plan.index('data-table="9"')]
        self.assertIn('<small class="floor-name" aria-hidden="true" data-user-content>Lan M.</small>', tile)
        self.assertIn("Lan &lt;Nguyen&gt; Thi Mai", tile)
        self.assertNotIn("floor-name", plan[plan.index('data-table="9"'):])
        self.assertEqual(booking_floor.guest_name("  Mai  "), "Mai")

    def test_parties_of_nine_book_online_and_larger_groups_are_told_to_call(self):
        with database(self.path) as db:
            db.execute("UPDATE booking_settings SET seats = 88, max_party = 9")
            location.save(db, {**location.load(db), "phone": "028 1234 5678"})
        with self.place(0x99, guests="9") as response:
            self.assertEqual(response.status, 200)
        with database(self.path) as db:
            self.assertEqual(db.execute("SELECT guests FROM booking_details").fetchone()[0], 9)
        with self.place(0x910, guests="10") as response:
            self.assertGreaterEqual(response.status, 400)
        with urlopen(self.url + "/book", timeout=5) as response:
            page = response.read().decode()
        self.assertIn('<option value="9">', page)
        self.assertNotIn('<option value="10">', page)
        self.assertIn("For 10 or more guests, please call the restaurant.", page)
        self.assertIn('href="tel:', page)

    def test_booking_filters_narrow_the_list_and_the_floor_plan(self):
        import booking_filters
        at = datetime(2026, 12, 10, 18, tzinfo=LOCAL_ZONE)
        with database(self.path) as db:
            db.execute("UPDATE booking_settings SET seats = 88, max_party = 9")
            bookings.insert_booking(db, "filter-nut", at, 2, "Lan Pham", "0912 345 678", (8,), note="Nut allergy")
            bookings.insert_booking(db, "filter-late", at.replace(hour=19), 4, "Oliver Smith", "", (9,))
            bookings.insert_booking(db, "filter-none", at.replace(hour=19), 2, "No Table", "", ())
            bookings.insert_booking(db, "filter-gone", at, 2, "Gone Guest", "", (10,), status="cancelled")
            rows = {row["name"]: row for row in db.execute("SELECT * FROM booking_details")}
        instant = at.replace(hour=17, minute=45)
        values, chosen = booking_filters.parse({}, date(2026, 12, 10), booking_floor.TABLES)

        def names(**changes):
            chosen_values = values | changes
            return sorted(name for name, row in rows.items() if booking_filters.matches(row, chosen_values, instant))

        self.assertEqual(names(), ["Lan Pham", "No Table", "Oliver Smith"])
        self.assertEqual(names(filter="cancelled"), ["Gone Guest"])
        self.assertEqual(names(**{"from": "18:30", "until": "19:30"}), ["No Table", "Oliver Smith"])
        self.assertEqual(names(table="9"), ["Oliver Smith"])
        self.assertEqual(names(q="345678"), ["Lan Pham"])
        self.assertEqual(names(q="oliver"), ["Oliver Smith"])
        self.assertEqual(names(q=rows["No Table"]["reference"].lower()), ["No Table"])
        self.assertEqual(names(special="1"), ["Lan Pham"])
        self.assertEqual(names(quick="soon"), ["Lan Pham"])
        self.assertEqual(names(quick="unassigned"), ["No Table"])
        self.assertEqual(sorted(n for n, r in rows.items() if booking_filters.matches(
            r, values | {"quick": "late"}, at.replace(hour=19, minute=10))), ["Lan Pham", "No Table", "Oliver Smith"])
        occupied = {8: rows["Lan Pham"]}
        self.assertEqual(booking_filters.dimmed_tables((8, 9), occupied, values | {"occupancy": "free"}, instant), {8})
        self.assertEqual(booking_filters.dimmed_tables((8, 9), occupied, values | {"occupancy": "taken"}, instant), {9})
        self.assertEqual(booking_filters.dimmed_tables((8, 9), occupied, values | {"q": "nobody"}, instant), {8, 9})
        week, _ = booking_filters.parse({"period": "week", "date": "2026-12-10"}, date(2026, 12, 10), booking_floor.TABLES)
        self.assertEqual(booking_filters.days(week, date(2026, 12, 10)), (date(2026, 12, 7), date(2026, 12, 14)))
        self.assertEqual(booking_filters.active_count(values), 0)
        self.assertEqual(booking_filters.active_count(values | {"q": "x", "special": "1", "period": "week"}), 3)
        bad, _ = booking_filters.parse({"table": "99", "from": "25:00", "filter": "nope"}, date(2026, 12, 10),
                                       booking_floor.TABLES)
        self.assertEqual((bad["table"], bad["from"], bad["filter"]), ("", "", "active"))

    def test_booking_page_keeps_filters_and_shows_notes(self):
        at = datetime(2026, 12, 10, 18, tzinfo=LOCAL_ZONE)
        with database(self.path) as db:
            db.execute("UPDATE booking_settings SET seats = 88, max_party = 9")
            bookings.insert_booking(db, "page-note", at, 2, "Lan Pham", "", (8,), note="Nut allergy")
            bookings.insert_booking(db, "page-plain", at, 4, "Oliver Smith", "", (9,))
            reference = db.execute("SELECT reference FROM bookings WHERE request_id = 'page-plain'").fetchone()[0]
        html = bookings.management_view
        with database(self.path) as db:
            page = html(db, "token", {"date": "2026-12-10", "time": "18:15", "special": "1", "q": "lan"})
        self.assertIn("Nut allergy", page)
        self.assertNotIn(f'id="booking-{reference}"', page)
        self.assertIn('data-table="9" title="Oliver Smith · 4 · 18:00–19:30" data-filtered="out"', page.replace('class="floor-table" data-state="confirmed" ', ''))
        self.assertIn('<span class="floor-note" aria-hidden="true">!</span>', page)
        self.assertIn('<input type="hidden" name="special" value="1">', page)
        self.assertIn('<input type="hidden" name="q" value="lan">', page)
        self.assertIn("Reset filters", page)
        with database(self.path) as db:
            plain = html(db, "token", {"date": "2026-12-10", "time": "18:15", "special": "1", "reset": "1"})
        self.assertIn(f'id="booking-{reference}"', plain)
        self.assertIn("No filters active", plain)

    def test_guests_can_leave_allergies_or_requests(self):
        data = urlencode({"date": "2026-12-10", "guests": "2", "time": "2026-12-10T12:00:00+07:00",
                          "name": "Note Guest", "phone": "0912345678", "request_id": "a" * 32,
                          "note": "  Nut   allergy "}).encode()
        with urlopen(Request(self.url + "/book", data=data), timeout=5) as response:
            self.assertIn("Nut allergy", response.read().decode())
        with database(self.path) as db:
            self.assertEqual(db.execute("SELECT note FROM bookings").fetchone()[0], "Nut allergy")
        long = urlencode({"date": "2026-12-10", "guests": "2", "time": "2026-12-10T12:30:00+07:00",
                          "name": "Note Guest", "phone": "0912345678", "request_id": "b" * 32, "note": "x" * 301}).encode()
        try:
            urlopen(Request(self.url + "/book", data=long), timeout=5)
            self.fail("Long note accepted")
        except HTTPError as error:
            with error:
                self.assertEqual(error.code, 400)

    def test_staff_can_move_a_large_booking_to_a_connected_group(self):
        at = datetime(2026, 12, 10, 18, tzinfo=LOCAL_ZONE)
        with database(self.path) as db:
            token = bookings.insert_booking(db, "move-large", at, 10, "Large group", "", (5, 6))
            row = db.execute("SELECT * FROM booking_details WHERE token = ?", (token,)).fetchone()
            group, _ = booking_floor.move_targets(db, row)[7]
            self.assertIn(7, group)
            self.assertTrue(booking_floor.connected(group))
            self.assertGreaterEqual(sum(booking_floor.SEATS[number] for number in group), row["guests"])
            value = ",".join(map(str, group))
            bookings.move_booking(db, {"reference": row["reference"], "assigned": "5,6", "tables": value})
            self.assertEqual(db.execute("SELECT table_numbers FROM booking_details WHERE token = ?", (token,)).fetchone()[0], value)

    def test_larger_room_reseats_upcoming_bookings(self):
        with database(self.path) as db:
            db.execute("ALTER TABLE booking_settings DROP COLUMN floor_layout")
            db.execute("UPDATE booking_settings SET seats = 24")
            at = datetime(2026, 12, 11, 18, tzinfo=LOCAL_ZONE)
            bookings.insert_booking(db, "old-large", at, 8, "Old layout", "", (6,))
            bookings.insert_booking(db, "old-pair", at, 2, "Old layout", "", (1,))
            bookings.initialize(db)
            self.assertEqual(bookings.settings(db)["seats"], booking_floor.CAPACITY)
            rows = db.execute("SELECT guests, table_numbers FROM booking_details ORDER BY guests").fetchall()
            for row in rows:
                seats = sum(booking_floor.SEATS[int(table)] for table in row["table_numbers"].split(","))
                self.assertGreaterEqual(seats, row["guests"])
            self.assertTrue(set(rows[0]["table_numbers"].split(",")).isdisjoint(rows[1]["table_numbers"].split(",")))

    def test_stylesheet_places_every_table(self):
        self.assertIn(booking_floor.placement_css(), Path("style.css").read_text(encoding="utf-8"))

    def test_list_shows_one_day_at_a_time(self):
        with database(self.path) as db:
            for day in (10, 11):
                bookings.insert_booking(db, f"day-{day}", datetime(2026, 12, day, 19, tzinfo=LOCAL_ZONE),
                                        2, f"Guest {day}", "", (12,))
            page = bookings.management_view(db, "csrf", {"date": "2026-12-11"})
            self.assertIn("Guest 11", page)
            self.assertNotIn("Guest 10", page)
            self.assertIn("date=2026-12-10", page)
            self.assertIn("date=2026-12-12", page)
            self.assertIn("Guest 10", bookings.management_view(db, "csrf", {}))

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

