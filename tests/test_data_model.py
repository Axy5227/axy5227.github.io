"""The menu, booking and payment tables and the one-time migrations into them."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app import MENU, MENU_SEED, database, initialize
import bookings
import catalog
import menu_options


class DataModelTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "model.sqlite3"
        initialize(self.path)

    def test_menu_json_only_seeds_the_menu_tables(self):
        with database(self.path) as db:
            menu = catalog.load(db)
            self.assertEqual(list(menu), [item["id"] for item in MENU_SEED])
            self.assertEqual(menu["margherita"]["allergens"], ["Wheat", "Milk"])
            self.assertEqual(catalog.categories(db), list(dict.fromkeys(item["category"] for item in MENU_SEED)))
            db.execute("UPDATE menu_items SET price = 1000 WHERE id = 'margherita'")
            catalog.seed_menu(db, [*MENU_SEED, {"id": "new-pizza", "category": "Pizza", "name": "New",
                                                "description": "Fresh.", "price": 5000, "allergens": ["Milk"]}])
            menu = catalog.load(db)
        self.assertEqual(menu["margherita"]["price"], 1000)
        self.assertEqual(menu["new-pizza"]["allergens"], ["Milk"])
        self.assertEqual(list(menu)[-1], "new-pizza")

    def test_options_come_from_tables_and_name_dishes_by_reference(self):
        size, toppings = menu_options.groups("margherita")
        self.assertEqual([choice["id"] for choice in size["choices"]], ["regular", "large"])
        self.assertEqual(toppings["choices"][1]["allergens"], ("Milk",))
        with database(self.path) as db:
            db.execute("UPDATE menu_items SET name = 'Funghi Classico' WHERE id = 'funghi'")
            menu_options.load(db)
            deal = menu_options.groups("pizza-deal")[0]["choices"]
            line = menu_options.resolve(catalog.load(db), "pizza-deal.funghi.water", 1)
        self.assertEqual(next(choice for choice in deal if choice["id"] == "funghi")["label"], "Funghi Classico")
        self.assertIn("Funghi Classico", line["options"])
        with database(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM option_choices WHERE label IS NOT NULL AND component IS NOT NULL").fetchone()[0], 0)

    def test_meal_deals_offer_every_drink_and_existing_menus_gain_new_choices(self):
        drinks = [choice["component"] for choice in menu_options.groups("pizza-deal")[1]["choices"]]
        self.assertEqual(drinks, ["vand", "still-water", "cola", "limonata", "peach-tea",
                                  "vietnamese-coffee", "elderflower-soda"])
        with database(self.path) as db:
            group = db.execute("SELECT id FROM option_groups WHERE item_id = 'pizza-deal' AND position = 1").fetchone()[0]
            db.execute("DELETE FROM option_choices WHERE group_id = ? AND choice_key NOT IN ('water', 'lemon', 'peach')", (group,))
            db.execute("UPDATE option_choices SET position = 1 WHERE group_id = ? AND choice_key = 'lemon'", (group,))
            menu_options.add_new_choices(db)
            menu_options.load(db)
            line = menu_options.resolve(catalog.load(db), "pizza-deal.margherita.elderflower", 1)
        self.assertEqual([c["id"] for c in menu_options.groups("pizza-deal")[1]["choices"]],
                         ["water", "still", "cola", "lemon", "peach", "coffee", "elderflower"])
        self.assertEqual(line["price"], 159000 + 24000)

    def test_old_menu_overrides_move_into_the_menu_tables_and_the_table_is_dropped(self):
        with database(self.path) as db:
            self.assertEqual(db.columns("menu_overrides"), set())
            db.execute("""CREATE TABLE menu_overrides (item_id TEXT PRIMARY KEY, fields TEXT NOT NULL, image BLOB,
                          image_type TEXT, is_custom INTEGER NOT NULL DEFAULT 0)""")
            db.execute("DELETE FROM schema_migrations WHERE name = '2026-12-menu-overrides'")
            db.execute("INSERT INTO menu_categories (name, normalized, position) VALUES ('Lunch', 'lunch', 50)")
            db.execute("INSERT INTO menu_overrides (item_id, fields, image, image_type, is_custom) VALUES (?, ?, ?, ?, 0)",
                       ("salad", json.dumps({"category": "Lunch", "name": "Big Salad", "description": "Greens.",
                                             "price": 99000, "allergens": ["Mustard"],
                                             "translations": {"da": {"name": "Stor salat", "description": ""}},
                                             "removable_ingredients": ["Cucumber", "Olives"]}), b"img", "image/png"))
            db.execute("INSERT INTO menu_overrides (item_id, fields, is_custom) VALUES (?, ?, 1)",
                       ("dish-" + "a" * 24, json.dumps({"category": "Lunch", "name": "Soup", "description": "Hot.",
                                                        "price": 50000, "allergens": []})))
            catalog.move_overrides(db)
            self.assertEqual(db.columns("menu_overrides"), set())
            catalog.move_overrides(db)
            menu = catalog.load(db)
        salad = menu["salad"]
        self.assertEqual((salad["name"], salad["category"], salad["price"], salad["allergens"]), ("Big Salad", "Lunch", 99000, ["Mustard"]))
        self.assertEqual(salad["translations"], {"da": {"name": "Stor salat", "description": ""}})
        self.assertEqual([entry[:2] for entry in salad["ingredients"]][0], ("cucumber", "Cucumber"))
        self.assertTrue(salad["has_image"])
        self.assertEqual(menu["dish-" + "a" * 24]["category"], "Lunch")
        self.assertTrue(menu["dish-" + "a" * 24]["is_custom"])

    def test_old_table_numbers_move_into_booking_tables(self):
        with database(self.path) as db:
            db.execute("DROP VIEW booking_details")
            db.execute("DROP TABLE booking_tables")
            db.execute("ALTER TABLE bookings ADD COLUMN table_numbers TEXT NOT NULL DEFAULT ''")
            db.execute("""INSERT INTO bookings (reference, token, request_id, starts_at, ends_at, guests, name, phone,
                          table_numbers, status) VALUES ('R1', 't1', 'q1', '2026-12-20T18:00:00+07:00',
                          '2026-12-20T19:30:00+07:00', 9, 'Group', '', '6,5', 'confirmed'),
                          ('R2', 't2', 'q2', '2026-12-19T18:00:00+07:00', '2026-12-19T19:30:00+07:00', 2, 'Pair', '',
                          '1', 'cancelled')""")
            db.execute("DELETE FROM schema_migrations WHERE name = '2026-12-booking-tables'")
            bookings.initialize(db)
            rows = {row["reference"]: row for row in db.execute("SELECT * FROM booking_details")}
            active = dict(db.execute("SELECT table_no, active FROM booking_tables").fetchall())
            columns = db.columns("bookings")
        self.assertEqual(rows["R1"]["table_numbers"], "5,6")
        self.assertFalse({"table_numbers", "legacy_table_numbers"} & columns)
        self.assertEqual(active, {5: 1, 6: 1, 1: 0})

    def test_the_kept_backup_column_of_table_numbers_is_dropped(self):
        with database(self.path) as db:
            db.execute("DROP VIEW booking_details")
            db.execute("ALTER TABLE bookings ADD COLUMN legacy_table_numbers TEXT")
            bookings.initialize(db)
            self.assertNotIn("legacy_table_numbers", db.columns("bookings"))
            self.assertIn("table_numbers", db.columns("booking_details"))

    def test_cancelling_a_booking_frees_its_tables(self):
        with database(self.path) as db:
            from datetime import datetime
            from operations import LOCAL_ZONE
            token = bookings.insert_booking(db, "free-me", datetime(2026, 12, 20, 18, tzinfo=LOCAL_ZONE), 2, "A", "", (1,))
            reference = db.execute("SELECT reference FROM bookings WHERE token = ?", (token,)).fetchone()[0]
            bookings.change_status(db, {"reference": reference, "status": "cancelled"})
            self.assertEqual(db.execute("SELECT active FROM booking_tables").fetchone()[0], 0)
            db.execute("DELETE FROM bookings")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM booking_tables").fetchone()[0], 0)

    def test_picked_up_card_and_cash_orders_are_paid(self):
        with database(self.path) as db:
            values = [(f"R{index}", f"q{index}", payment, status, f"{index:048x}")
                      for index, (payment, status) in enumerate((("card", "completed"), ("cash", "completed"),
                                                                 ("cash", "new"), ("card", "cancelled")))]
            db.executemany("""INSERT INTO orders (reference, request_id, name, phone, note, items, total, payment,
                              status, receipt_token) VALUES (?, ?, 'Guest', '', '', '[]', 1000, ?, ?, ?)""", values)
            db.execute("DELETE FROM schema_migrations WHERE name = '2026-12-paid-at-pickup'")
            import migrations
            migrations.apply(db)
            paid = dict(db.execute("SELECT reference, paid FROM orders").fetchall())
        self.assertEqual(paid, {"R0": 1, "R1": 1, "R2": 0, "R3": 0})

    def test_mushroom_arancini_becomes_arancini_al_ragu_and_needs_a_new_approval(self):
        import allergens
        import migrations
        with database(self.path) as db:
            db.execute("UPDATE menu_items SET name = 'Mushroom Arancini', description = 'Old' WHERE id = 'arancini'")
            old = catalog.load(db)["arancini"]
            db.execute("""INSERT INTO allergen_reviews (item_id, option_key, names, fingerprint, reviewed_at)
                          VALUES ('arancini', '', '["Milk"]', ?, '2026-12-01')""", (allergens.base_fingerprint(old),))
            db.execute("INSERT INTO demo_allergen_reviews VALUES ('arancini', '', '[]', 'old')")
            db.execute("DELETE FROM schema_migrations WHERE name = '2026-12-arancini-al-ragu'")
            migrations.apply(db)
            item = catalog.load(db)["arancini"]
            review = db.execute("SELECT fingerprint FROM allergen_reviews WHERE item_id = 'arancini'").fetchone()[0]
            demo = db.execute("SELECT COUNT(*) FROM demo_allergen_reviews WHERE item_id = 'arancini'").fetchone()[0]
            # A dish staff renamed themselves is left as it is.
            db.execute("UPDATE menu_items SET name = 'Staff name' WHERE id = 'arancini'")
            db.execute("DELETE FROM schema_migrations WHERE name = '2026-12-arancini-al-ragu'")
            migrations.apply(db)
            kept = catalog.load(db)["arancini"]["name"]
        self.assertEqual((item["name"], item["description"]), (MENU["arancini"]["name"], MENU["arancini"]["description"]))
        self.assertEqual(item["name"], "Arancini al ragù")
        self.assertNotEqual(review, allergens.base_fingerprint(item))
        self.assertEqual((demo, kept), (0, "Staff name"))

    def test_foreign_keys_are_enforced(self):
        with database(self.path) as db:
            with self.assertRaises(Exception):
                db.execute("INSERT INTO menu_item_allergens (item_id, allergen, position) VALUES ('missing', 'Milk', 0)")
        self.assertIn("margherita", MENU)


if __name__ == "__main__":
    unittest.main()
