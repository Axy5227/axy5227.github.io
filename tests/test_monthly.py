"""Checks for the pizza of the month: its schedule, the menu, orders and the admin form."""

from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import RestaurantServer, chatbot_context, database, initialize
import catalog
import monthly
from operations import LOCAL_ZONE, order_window, pickup_slots


class MonthlyTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "site.sqlite3"
        initialize(self.path)

    def offer(self, day):
        with database(self.path) as db:
            return monthly.offer(db, catalog.load(db), day)

    def test_the_dish_changes_with_the_month(self):
        self.assertIsNone(self.offer(date(2026, 11, 30)))
        coming = self.offer(date(2026, 12, 26))
        self.assertEqual((coming["item_id"], coming["active"], coming["starts"]), ("chanterelle", False, "2027-01-01"))
        january = self.offer(date(2027, 1, 31))
        self.assertEqual((january["item_id"], january["active"], january["until"], january["next"]),
                         ("chanterelle", True, "2027-01-31", "smoked-salmon"))
        self.assertEqual(self.offer(date(2027, 2, 1))["item_id"], "smoked-salmon")
        self.assertIsNone(self.offer(date(2027, 3, 1)))

    def test_a_dish_can_run_for_several_months(self):
        with database(self.path) as db:
            monthly.save(db, {"month-2026-12": "chanterelle", "month-2027-02": "none"}, date(2026, 12, 26))
            db.commit()
        current = self.offer(date(2026, 12, 26))
        self.assertEqual((current["active"], current["until"], current["next"]), (True, "2027-01-31", None))

    def test_only_dishes_from_the_category_can_be_planned(self):
        with database(self.path) as db, self.assertRaises(ValueError):
            monthly.save(db, {"month-2027-01": "margherita"}, date(2026, 12, 26))

    def test_admin_choices_survive_a_restart(self):
        with database(self.path) as db:
            monthly.save(db, {"month-2027-01": "none"}, date(2026, 12, 26))
            db.commit()
        initialize(self.path)
        self.assertEqual(self.offer(date(2027, 1, 5)), self.offer(date(2027, 1, 31)))
        self.assertFalse(self.offer(date(2027, 1, 5))["active"])

    def test_menu_order_and_chatbot_follow_the_month(self):
        settings = {"hours": [["11:00", "22:00"]] * 7, "lead": 25, "paused": False}
        noon = datetime(2027, 1, 30, 12, tzinfo=LOCAL_ZONE)
        with (patch("monthly.today", return_value=noon.date()) as today,
              patch("app.operations.order_window", return_value=order_window(settings, noon)),
              patch("app.operations.pickup_slots", return_value=pickup_slots(settings, noon)),
              RestaurantServer(("127.0.0.1", 0), self.path, False, True, classroom_demo=True) as server):
            Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_port}"

            def menu():
                return {item["id"]: item for item in json.load(urlopen(base + "/api/menu"))}

            def order(number, **extra):
                payload = {"request_id": f"monthly-order-{number:020}", "name": "Test", "phone": "0912345678",
                           "note": "", "payment": "card", "items": {"chanterelle": 1}, **extra}
                request = Request(base + "/api/orders", json.dumps(payload).encode(), {"Content-Type": "application/json"})
                try:
                    return urlopen(request).status, ""
                except HTTPError as error:
                    return error.code, json.load(error).get("code")

            dishes = menu()
            self.assertNotIn("smoked-salmon", dishes)
            self.assertTrue(dishes["chanterelle"]["available"])
            self.assertEqual(dishes["chanterelle"]["monthly"]["until"], "2027-01-31")
            self.assertIsNone(dishes["margherita"]["monthly"])
            self.assertEqual(order(1), (201, ""))
            self.assertEqual(order(2, pickup_at="2027-01-31T18:00:00+07:00"), (201, ""))
            self.assertEqual(order(3, pickup_at="2027-02-01T18:00:00+07:00"), (409, "monthly_unavailable"))
            self.assertEqual(order(4, items={"smoked-salmon": 1}), (409, "monthly_unavailable"))
            self.assertEqual(order(5, items={"margherita.regular.none": 1}, pickup_at="2027-02-01T18:00:00+07:00"), (201, ""))

            today.return_value = date(2026, 12, 26)
            self.assertFalse(menu()["chanterelle"]["available"])
            self.assertEqual(order(6), (409, "monthly_unavailable"))
            with database(self.path) as db:
                self.assertIn("CANNOT be ordered yet", chatbot_context(db))
            today.return_value = date(2027, 3, 1)
            self.assertNotIn("chanterelle", menu())
            with database(self.path) as db:
                self.assertNotIn("Chanterelle", chatbot_context(db))


if __name__ == "__main__":
    unittest.main()
