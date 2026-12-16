"""The demo fills the kitchen queue with fictional orders."""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import app
import demo_orders
import operations
from app import MENU, database, initialize


class DemoOrderTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "orders.sqlite3"
        initialize(self.path)
        self.now = datetime(2026, 12, 18, 12, 30, tzinfo=timezone.utc)  # Friday 19:30 in Vietnam

    def test_orders_look_like_a_busy_restaurant_and_are_added_once(self):
        with database(self.path) as db:
            added = demo_orders.refresh(db, MENU, self.now)
            self.assertGreater(added, 60)
            self.assertEqual(demo_orders.refresh(db, MENU, self.now), 0)
            rows = db.execute("SELECT * FROM orders").fetchall()
            self.assertEqual(len(rows), added)
            self.assertLessEqual({"new", "accepted", "ready", "completed"}, {row["status"] for row in rows})
            self.assertLessEqual({"card", "cash", "demo", "qr"}, {row["payment"] for row in rows})
            self.assertTrue(any(row["gift_amount"] for row in rows))
            self.assertTrue(all(row["phone"] == "" for row in rows))
            self.assertTrue(all(row["created"] <= "2026-12-18 12:30:00" for row in rows))
            # Real guests can still order: demo orders use at most half of each pickup slot.
            capacity = operations.settings(db)["capacity"]
            load = operations.pickup_load(db, "2026-12-18", "2026-12-19")
            self.assertLessEqual(max(load.values()), max(1, capacity // 2))
            page = app.order_cards(app.kitchen_orders(db), "csrf")
            self.assertNotIn(" · </span>", page)

    def test_past_orders_are_completed_later_and_old_ones_removed(self):
        with database(self.path) as db:
            demo_orders.refresh(db, MENU, self.now)
            later = datetime(2026, 12, 26, 3, tzinfo=timezone.utc)
            demo_orders.refresh(db, MENU, later)
            statuses = {row[0] for row in db.execute("SELECT status FROM orders WHERE pickup_at < '2026-12-25'")}
            self.assertLessEqual(statuses, {"completed", "cancelled"})
            self.assertIsNone(db.execute("SELECT 1 FROM orders WHERE pickup_at < '2026-12-19'").fetchone())


if __name__ == "__main__":
    unittest.main()
