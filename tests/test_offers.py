"""Checks for event enquiries, the pizza school and dishes that are ordered ahead."""

from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from app import RestaurantServer, chatbot_context, database, initialize, provision_admin
import catalog
import events
import gifts
import operations
import preorder
import retention
import school

NOW = datetime(2027, 1, 5, 12, tzinfo=operations.LOCAL_ZONE)  # A Tuesday.
GUEST = {"name": "Anna", "phone": "0901234567"}


class OfferTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "site.sqlite3"
        initialize(self.path)
        clock = patch("bookings.now", lambda: NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def enquiry(self, db, key="a", **changes):
        form = GUEST | {"request_id": key * 32, "kind": "company", "place": "guest", "date": "2027-02-12",
                        "guests": "35", "email": "anna@example.com", "message": "Lunch <b>"} | changes
        return events.by_token(db, events.send(db, form))

    def places(self, db, key, guests, **changes):
        evening = str(school.evenings(db)[0]["id"])
        return school.by_token(db, school.book(db, GUEST | {
            "request_id": key * 32, "evening": evening, "guests": str(guests)} | changes))

    def test_an_offer_is_written_read_and_accepted(self):
        with database(self.path) as db:
            row = self.enquiry(db)
            self.assertEqual(self.enquiry(db)["id"], row["id"])
            self.assertEqual(events.waiting(db), 1)
            self.assertIn("Lunch &lt;b&gt;", events.admin_view(db, "csrf"))
            with self.assertRaises(ValueError):
                events.answer(db, row, {"answer": "accept", "offer": events.fingerprint(row)})
            offer = {"action": "offer", "reference": row["reference"], "status": "new", "offer": "Six pizzas", "price": "9000000"}
            events.update(db, offer)
            read = events.by_token(db, row["token"])
            events.update(db, offer | {"status": "offered", "price": "9500000"})
            newest = events.by_token(db, row["token"])
            with self.assertRaises(ValueError):
                events.answer(db, newest, {"answer": "accept", "offer": events.fingerprint(read)})
            events.answer(db, newest, {"answer": "accept", "offer": events.fingerprint(newest)})
            accepted = events.by_token(db, row["token"])
            self.assertEqual((accepted["status"], accepted["price"], events.waiting(db)), ("accepted", 9500000, 0))
            with self.assertRaises(ValueError):
                events.update(db, offer | {"status": "accepted"})

    def test_an_enquiry_needs_valid_details(self):
        with database(self.path) as db:
            for wrong in ({"guests": "9"}, {"guests": "301"}, {"date": "2027-01-07"}, {"date": "2028-02-12"}, {"email": "anna"},
                          {"phone": "12"}, {"name": " "}, {"kind": "x"}, {"message": "x" * 1001}, {"request_id": "x"}):
                with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                    self.enquiry(db, **wrong)

    def test_an_evening_cannot_be_overbooked(self):
        with database(self.path) as db:
            first = self.places(db, "a", 11)
            self.assertEqual(self.places(db, "a", 11)["id"], first["id"])
            with self.assertRaises(ValueError):
                self.places(db, "b", 2)
            self.places(db, "c", 1)
            self.assertEqual(school.left(school.evenings(db)[0]), 0)
            self.assertIn("Fully booked", school.page(db))
            school.update(db, {"action": "cancel-booking", "reference": first["reference"], "confirm": "1"})
            self.assertEqual(school.left(school.evenings(db)[0]), 11)

    def test_a_gift_card_pays_for_a_place_and_gets_its_money_back(self):
        with database(self.path) as db:
            gifts.purchase(db, {"request_key": "f" * 32, "amount": str(gifts.SCHOOL_PRICE)})
            code = db.execute("SELECT code FROM gift_cards").fetchone()["code"]
            row = self.places(db, "a", 2, gift_code=gifts.formatted(code))
            self.assertEqual((row["total"], row["gift_amount"]), (1380000, 690000))
            self.assertEqual(gifts.card_for(db, code)["balance"], 0)
            with self.assertRaises(ValueError):
                self.places(db, "b", 1, gift_code=code)
            evening = {"action": "cancel-evening", "evening": str(row["evening_id"])}
            with self.assertRaises(ValueError):
                school.update(db, evening)
            school.update(db, evening | {"confirm": "1"})
            with self.assertRaises(ValueError):
                school.update(db, evening | {"confirm": "1"})
            self.assertEqual(gifts.card_for(db, code)["balance"], gifts.SCHOOL_PRICE)
            cancelled = school.by_token(db, row["token"])
            self.assertIn("Gift credit returned", school.confirmation_view(cancelled, ""))
            self.assertNotIn("11-01-2027", school.page(db))

    def test_staff_add_evenings(self):
        form = {"action": "create", "date": "2027-03-01", "from": "17:00", "to": "20:00", "seats": "8", "price": "500000"}
        with database(self.path) as db:
            school.update(db, form)
            for wrong in ({}, {"date": "2027-01-05"}, {"date": "2027-03-02", "to": "16:00"}, {"date": "2027-03-02", "seats": "0"},
                          {"date": "2027-03-02", "price": "x"}):
                with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                    school.update(db, form | wrong)
            added = school.evenings(db)[-1]
            self.assertEqual((added["starts_at"], added["seats"]), ("2027-03-01T17:00:00+07:00", 8))

    def test_first_evenings_are_added_once(self):
        with database(self.path) as db:
            db.execute("DELETE FROM class_evenings")
            db.execute("DELETE FROM dish_rules")
        initialize(self.path)
        with database(self.path) as db:
            self.assertEqual((school.evenings(db), preorder.rules(db)), ([], {}))

    def test_details_are_removed_after_a_year(self):
        with database(self.path) as db:
            self.enquiry(db)
            self.places(db, "a", 2, note="Nuts")
            retention.purge(db, datetime(2028, 1, 15, tzinfo=timezone.utc))
            self.assertEqual(db.execute("SELECT name, phone, note, guests FROM class_bookings").fetchone()[:], ("", "", "", 2))
            self.assertEqual(db.execute("SELECT name FROM event_requests").fetchone()[0], "Anna")
            retention.purge(db, datetime(2028, 3, 1, tzinfo=timezone.utc))
            self.assertEqual(db.execute("SELECT name, phone, email, message FROM event_requests").fetchone()[:], ("", "", "", ""))

    def test_the_chatbot_knows_the_offers(self):
        with database(self.path) as db:
            self.places(db, "a", 12)
            context = chatbot_context(db)
        for words in ("Monday 2027-01-11, 18:00–21:00: 690.000 VND per person, FULL", "EVENTS AND CATERING",
                      "Dough Kit for Six Pizzas: earliest pickup 2027-01-06"):
            self.assertIn(words, context)

    def test_the_first_kit_is_changed_unless_staff_did(self):
        first = "UPDATE menu_items SET name = 'Dough Kit for Two', price = ? WHERE id = 'dough-kit'"
        for price, expected in ((149000, 450000), (160000, 160000)):
            with database(self.path) as db:
                db.execute(first, (price,))
                db.execute("DELETE FROM schema_migrations WHERE name = '2026-12-dough-kit-for-six'")
                db.execute("DELETE FROM menu_item_allergens WHERE item_id = 'dough-kit' AND allergen <> 'Wheat'")
                db.commit()
            initialize(self.path)
            with database(self.path) as db:
                kit = catalog.load(db)["dough-kit"]
            self.assertEqual(kit["price"], expected)
            self.assertEqual("Milk" in kit["allergens"], expected == 450000)

    def test_the_dough_is_sold_alone(self):
        with database(self.path) as db:
            self.assertEqual(preorder.offers(db)["dough-ball"]["left"]["2027-01-06"], 60)
            self.assertNotIn("frying pan", preorder.page(db))
            self.assertIn("/#dough-ball", preorder.page(db))
            preorder.check(db, [{"dish_id": "dough-ball", "quantity": 4}], "2027-01-06T18:00:00+07:00")
            with self.assertRaises(ValueError):
                preorder.check(db, [{"dish_id": "dough-ball", "quantity": 4}], "2027-01-05T18:00:00+07:00")

    def test_the_dough_kit_is_ordered_ahead_and_limited_for_each_day(self):
        config = {"hours": [["11:00", "22:00"]] * 7, "lead": 25, "paused": False}
        window = operations.order_window(config, NOW) | {"scheduled_slots": operations.pickup_slots(config, NOW)}
        with (patch("app.Handler.pickup_availability", lambda handler, db: window),
              RestaurantServer(("127.0.0.1", 0), self.path, False, True, classroom_demo=True) as server):
            Thread(target=server.serve_forever, daemon=True).start()
            address = f"http://127.0.0.1:{server.server_port}"

            def order(key, count, pickup="", **items):
                body = GUEST | {"request_id": key * 32, "note": "", "payment": "card", "items": {"dough-kit": count} | items}
                body |= {"pickup_at": pickup} if pickup else {}
                request = Request(address + "/api/orders", json.dumps(body).encode(), {"Content-Type": "application/json"})
                try:
                    with urlopen(request) as response:
                        return response.status, json.load(response)
                except HTTPError as error:
                    with error:
                        return error.code, json.load(error)

            def kit():
                with urlopen(address + "/api/menu") as response:
                    return next(item for item in json.load(response) if item["id"] == "dough-kit")

            wednesday, thursday = "2027-01-06T18:00:00+07:00", "2027-01-07T18:00:00+07:00"
            try:
                self.assertEqual(order("a", 1)[1]["code"], "preorder_unavailable")
                self.assertEqual(order("a", 1, "2027-01-05T18:00:00+07:00")[0], 409)
                self.assertEqual(order("b", 11, wednesday)[0], 409)
                self.assertEqual(order("c", 8, wednesday, vand=1)[0], 201)
                self.assertEqual(kit()["preorder"]["left"]["2027-01-06"], 2)
                self.assertEqual(order("d", 3, wednesday)[0], 409)
                self.assertEqual(order("d", 3, thursday)[0], 201)
                with database(self.path) as db:
                    db.execute("UPDATE orders SET status = 'cancelled'")
                    db.commit()
                self.assertEqual(kit()["preorder"]["left"]["2027-01-06"], 10)
            finally:
                server.shutdown()

    def test_the_pages_work_for_guests_and_staff(self):
        provision_admin(self.path, "", classroom_demo=True)
        with RestaurantServer(("127.0.0.1", 0), self.path, False, True, classroom_demo=True) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            address = f"http://127.0.0.1:{server.server_port}"
            guest, staff = build_opener(), build_opener(HTTPCookieProcessor())

            def send(browser, page, **form):
                try:
                    with browser.open(address + page, urlencode(form).encode()) as response:
                        return response.status, response.url, response.read().decode()
                except HTTPError as error:
                    with error:
                        return error.code, error.url, error.read().decode()

            try:
                for page in ("/events", "/pizza-school", "/dough-kit"):
                    with guest.open(address + page + "?lang=da") as response:
                        self.assertIn("Hurtige links", response.read().decode())
                for photo in ("/school.webp", "/dough-kit.webp", "/dough-balls.webp"):
                    with guest.open(address + photo) as response:
                        self.assertEqual(response.headers["Content-Type"], "image/webp")
                with self.assertRaises(HTTPError) as missing:
                    guest.open(address + "/pizza-school-booking?booking=" + "0" * 48)
                missing.exception.close()
                self.assertEqual(missing.exception.code, 404)
                for page in ("/admin/events", "/admin/school"):
                    with guest.open(address + page) as response:
                        self.assertTrue(response.url.endswith("/admin/login"))
                enquiry = GUEST | {"request_id": "a" * 32, "kind": "birthday", "place": "restaurant", "date": "2027-02-12",
                                   "guests": "20", "email": "anna@example.com"}
                self.assertEqual(send(guest, "/events", **enquiry | {"guests": "2"})[0], 400)
                status, private, page = send(guest, "/events", **enquiry)
                self.assertIn("Waiting for an offer", page)
                send(staff, "/admin/login", username="Testadmin", password="admin123")
                with database(self.path) as db:
                    csrf = db.execute("SELECT csrf FROM sessions").fetchone()["csrf"]
                    row = db.execute("SELECT * FROM event_requests").fetchone()
                    evening = school.evenings(db)[0]["id"]
                offer = {"action": "offer", "reference": row["reference"], "status": "new", "offer": "Buffet", "price": "5000000"}
                self.assertEqual(send(staff, "/admin/events", csrf="wrong", **offer)[0], 403)
                self.assertIn("Changes saved.", send(staff, "/admin/events", csrf=csrf, **offer)[2])
                with database(self.path) as db:
                    mark = events.fingerprint(events.by_token(db, row["token"]))
                self.assertIn("The date is yours.", send(
                    guest, "/event-request", request=row["token"], offer=mark, answer="accept")[2])
                booked = send(guest, "/pizza-school", **GUEST | {"request_id": "b" * 32, "evening": evening, "guests": 2})
                self.assertIn("Your evening is booked", booked[2])
                self.assertIn("0901234567", send(staff, "/admin/school", csrf=csrf, action="create")[2])
                saved = send(staff, "/admin/menu-preorder", csrf=csrf, item="dough-kit", days=2, limit=4, action="save")
                self.assertEqual(saved[0], 200)
                with database(self.path) as db:
                    self.assertEqual(preorder.offers(db)["dough-kit"]["first"], "2027-01-07")
                self.assertEqual(send(staff, "/admin/menu-preorder", csrf=csrf, item="nothing", action="save")[0], 400)
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
