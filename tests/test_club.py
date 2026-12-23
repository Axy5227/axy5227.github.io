"""Customer club tables, accounts and the rules the database enforces."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from urllib.request import Request, urlopen

from app import RestaurantServer, database, initialize, provision_admin
import club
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


class AccountTests(unittest.TestCase):
    guest = {"name": "Test  Guest", "email": "Guest@Example.com", "password": "a fictional password"}

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.target = Path(directory.name) / "accounts.sqlite3"
        initialize(self.target)
        self.serve()

    def serve(self):
        self.server = RestaurantServer(("127.0.0.1", 0), self.target, False, True, classroom_demo=True)
        self.addCleanup(self.server.server_close)
        worker = Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def call(self, action, payload=None, session="", query=""):
        headers = {"Content-Type": "application/json"} | ({"X-Customer-Session": session} if session else {})
        data = None if action == "me" else json.dumps(payload or {}).encode()
        address = f"http://127.0.0.1:{self.server.server_port}/api/club/{action}{query}"
        with urlopen(Request(address, data=data, headers=headers), timeout=10) as response:
            return json.load(response)

    def count(self, table):
        with database(self.target) as db:
            return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def test_sign_up_gives_one_welcome_reward_and_a_session(self):
        session = self.call("signup", self.guest)["session"]
        account = self.call("me", session=session)
        self.assertEqual((account["name"], account["email"], account["phone"]), ("Test Guest", "Guest@Example.com", ""))
        reward, = account["rewards"]
        self.assertEqual({key: reward[key] for key in club.WELCOME}, club.WELCOME)
        self.assertAlmostEqual(reward["expires"], time.time() + 14 * 24 * 3600, delta=60)
        with database(self.target) as db:
            row = db.execute("SELECT c.digest, s.token FROM customers c JOIN customer_sessions s ON s.customer_id = c.id").fetchone()
        self.assertNotIn(self.guest["password"].encode(), bytes(row["digest"]))
        self.assertNotEqual(row["token"], session)

    def test_the_same_inbox_cannot_sign_up_twice(self):
        with ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(lambda email: self.call("signup", self.guest | {"email": email}),
                                    ("guest@example.com", "GUEST@example.com", " guest+one@example.com", "guest+two@example.com")))
        self.assertEqual(sum("session" in answer for answer in answers), 1)
        self.assertEqual((self.count("customers"), self.count("rewards")), (1, 1))
        self.assertEqual(self.call("signup", self.guest, query="?lang=da")["error"],
                         "Der findes allerede en konto med denne e-mail. Log ind i stedet.")

    def test_invalid_details_create_nothing(self):
        for change in ({"name": " "}, {"name": "x" * 81}, {"name": 5}, {"email": "guest"}, {"email": "a b@example.com"},
                       {"email": "+tag@example.com"}, {"email": None}, {"password": "short"}, {"password": "x" * 257}):
            with self.subTest(change=change):
                self.assertIn("error", self.call("signup", self.guest | change))
        self.assertIn("error", self.call("signup", ["not", "a", "form"]))
        self.assertEqual(self.count("customers"), 0)

    def test_sign_in_and_sign_out(self):
        first = self.call("signup", self.guest)["session"]
        wrong = self.call("login", self.guest | {"password": "another password"})
        self.assertEqual(wrong, self.call("login", self.guest | {"email": "nobody@example.com"}))
        self.assertEqual(wrong, {"error": "Incorrect email or password."})
        second = self.call("login", self.guest | {"email": "guest@example.com"})["session"]
        self.call("logout", session=first)
        self.assertEqual(self.call("me", session=first), {"signed_in": False})
        self.assertTrue(self.call("me", session=second)["signed_in"])
        with database(self.target) as db:
            db.execute("UPDATE customer_sessions SET expires = ?", (int(time.time()),))
        for session in (second, "", "x" * 43, "not a session"):
            self.assertEqual(self.call("me", session=session), {"signed_in": False})

    def test_a_customer_session_does_not_open_admin(self):
        session = self.call("signup", self.guest)["session"]
        with urlopen(Request(f"http://127.0.0.1:{self.server.server_port}/admin", headers={
                "Cookie": f"restaurant_admin={session}", "X-Customer-Session": session})) as response:
            self.assertTrue(response.url.endswith("/admin/login"))

    def test_guessing_is_limited_without_blocking_admin(self):
        provision_admin(self.target, "", classroom_demo=True)
        self.call("signup", self.guest)
        answers = [self.call("login", self.guest | {"password": "wrong password"})["error"] for _ in range(9)]
        self.assertEqual(answers, ["Incorrect email or password."] * 8 + ["Too many attempts. Try again shortly."])
        self.assertIn("session", self.call("signup", self.guest | {"email": "other@example.com"}))
        self.assertTrue(self.server.allow_login("127.0.0.1"))

    def test_deleting_the_account_needs_the_password(self):
        session = self.call("signup", self.guest)["session"]
        self.assertEqual(self.call("delete", {"password": self.guest["password"]}), {"error": "Sign in to your account first."})
        self.assertEqual(self.call("delete", {"password": "wrong password"}, session), {"error": "Incorrect password."})
        self.assertEqual(self.call("delete", {"password": self.guest["password"]}, session), {})
        self.assertEqual([self.count(table) for table in ("customers", "customer_sessions", "rewards")], [0, 0, 0])

    def test_unused_demo_accounts_are_removed_after_90_days(self):
        self.call("signup", self.guest)
        self.call("signup", self.guest | {"email": "active@example.com"})
        with database(self.target) as db:
            db.execute("UPDATE customers SET last_seen = ? WHERE email_key = 'guest@example.com'",
                       (int(time.time()) - club.INACTIVE_SECONDS,))
            club.purge(db)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 2)
            club.purge(db, inactive_accounts=True)
            self.assertEqual([row[0] for row in db.execute("SELECT email_key FROM customers")], ["active@example.com"])


if __name__ == "__main__":
    unittest.main()
