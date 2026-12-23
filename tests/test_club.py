"""Customer club tables and the rules the database enforces."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app import database, initialize
from storage import INTEGRITY_ERRORS


def add_customer(db, email):
    return db.execute("""INSERT INTO customers (email, email_key, name, salt, digest, last_seen)
                         VALUES (?, ?, 'Test Guest', ?, ?, 0) RETURNING id""",
                      (email, email, b"salt", b"digest")).fetchone()["id"]


def add_order(db, reference):
    db.execute("""INSERT INTO orders (reference, request_id, receipt_token, name, phone, note, items, total)
                  VALUES (?, ?, ?, 'Test Guest', '0900000000', '', '[]', 139000)""",
               (reference, "request-" + reference, "receipt-" + reference))


def add_reward(db, customer, source="welcome", status="available", phone=None, reference=None, value=10):
    return db.execute("""INSERT INTO rewards (customer_id, source, kind, value, expires, status, phone_key, order_ref)
                         VALUES (?, ?, 'percent', ?, 0, ?, ?, ?) RETURNING id""",
                      (customer, source, value, status, phone, reference)).fetchone()["id"]


class ClubTableTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.target = Path(directory.name) / "club.sqlite3"
        initialize(self.target)

    def rejected(self, action):
        with self.assertRaises(INTEGRITY_ERRORS), database(self.target) as db:
            action(db)

    def test_orders_from_before_the_club_are_unchanged(self):
        with database(self.target) as db:
            add_order(db, "OLD1")
            db.execute("DROP INDEX orders_by_customer")
            for column in ("customer_id", "reward_id", "discount_amount", "discount_label"):
                db.execute(f"ALTER TABLE orders DROP COLUMN {column}")
            before = dict(db.execute("SELECT * FROM orders").fetchone())
        initialize(self.target)
        initialize(self.target)
        with database(self.target) as db:
            after = dict(db.execute("SELECT * FROM orders").fetchone())
        self.assertEqual(after, before | {"customer_id": None, "reward_id": None,
                                          "discount_amount": 0, "discount_label": ""})

    def test_an_email_has_one_account(self):
        with database(self.target) as db:
            add_customer(db, "guest@example.com")
        self.rejected(lambda db: add_customer(db, "guest@example.com"))

    def test_a_customer_gets_one_first_order_reward(self):
        with database(self.target) as db:
            customer = add_customer(db, "guest@example.com")
            add_reward(db, customer)
            add_reward(db, customer, "points")
            add_reward(db, customer, "points")
        self.rejected(lambda db: add_reward(db, customer, "wheel"))

    def test_a_phone_number_claims_one_first_order_reward(self):
        with database(self.target) as db:
            first, second = add_customer(db, "one@example.com"), add_customer(db, "two@example.com")
            reward = add_reward(db, first, status="reserved", phone="phone")
        self.rejected(lambda db: add_reward(db, second, status="used", phone="phone"))
        with database(self.target) as db:
            # A cancelled order releases the reward, and the number with it.
            db.execute("UPDATE rewards SET status = 'available', phone_key = NULL WHERE id = ?", (reward,))
            add_reward(db, second, status="used", phone="phone")

    def test_deleting_an_account_keeps_the_order_and_the_used_reward(self):
        with database(self.target) as db:
            customer = add_customer(db, "guest@example.com")
            add_order(db, "ORDER1")
            reward = add_reward(db, customer, status="used", phone="phone", reference="ORDER1")
            db.execute("UPDATE orders SET customer_id = ?, reward_id = ?, discount_amount = 13900", (customer, reward))
            db.execute("INSERT INTO customer_sessions VALUES ('token', ?, 0)", (customer,))
            db.execute("DELETE FROM customers WHERE id = ?", (customer,))
        with database(self.target) as db:
            order = db.execute("SELECT customer_id, reward_id, discount_amount FROM orders").fetchone()
            self.assertEqual(tuple(order), (None, reward, 13900))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM customer_sessions").fetchone()[0], 0)
            other = add_customer(db, "new@example.com")
        self.rejected(lambda db: add_reward(db, other, status="reserved", phone="phone"))

    def test_invalid_values_are_rejected(self):
        with database(self.target) as db:
            customer = add_customer(db, "guest@example.com")
            add_order(db, "ORDER1")
        self.rejected(lambda db: add_reward(db, customer, value=101))
        self.rejected(lambda db: add_reward(db, customer, status="lost"))
        self.rejected(lambda db: add_reward(db, customer, reference="MISSING"))
        self.rejected(lambda db: db.execute("UPDATE orders SET discount_amount = -1"))


if __name__ == "__main__":
    unittest.main()
