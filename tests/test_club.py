"""Customer club tables, accounts and the rules the database enforces."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
from datetime import date, datetime, timedelta
import re
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from app import RestaurantServer, chatbot_context, database, initialize, provision_admin
import birthday
import catalog
import club
import points
import gifts
import localization
import newsletter
import privacy
import wheel
from operations import LOCAL_ZONE, order_window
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


class ServerCase(unittest.TestCase):
    guest = {"name": "Test  Guest", "email": "Guest@Example.com", "password": "a fictional password"}

    wheel = 0

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.target = Path(directory.name) / "accounts.sqlite3"
        initialize(self.target)
        self.serve()

    def serve(self):
        # Without the wheel, a new account gets the fixed discount right away.
        with database(self.target) as db:
            db.execute("UPDATE club_settings SET wheel = ?, minimum = 150000, maximum = 100000, days = 14", (self.wheel,))
        self.server = RestaurantServer(("127.0.0.1", 0), self.target, False, True, classroom_demo=True)
        self.addCleanup(self.server.server_close)
        worker = Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def call(self, action, payload=None, session="", query=""):
        headers = {"Content-Type": "application/json"}
        payload = {} if payload is None else payload
        data = json.dumps(payload | {"session": session} if session else payload).encode()
        address = f"http://127.0.0.1:{self.server.server_port}/api/club/{action}{query}"
        with urlopen(Request(address, data=data, headers=headers), timeout=10) as response:
            return json.load(response)

    def count(self, table):
        with database(self.target) as db:
            return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class AccountTests(ServerCase):
    def test_sign_up_gives_one_welcome_reward_and_a_session(self):
        session = self.call("signup", self.guest)["session"]
        account = self.call("me", session=session)
        self.assertEqual((account["name"], account["email"], account["phone"]), ("Test Guest", "Guest@Example.com", ""))
        reward, = account["rewards"]
        self.assertEqual([reward[key] for key in ("source", "kind", "value", "minimum", "maximum")],
                         ["welcome", "percent", club.WELCOME, 150000, 100000])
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
                "Cookie": f"restaurant_admin={session}"})) as response:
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

    def test_unused_accounts_are_removed_after_90_days(self):
        self.call("signup", self.guest)
        self.call("signup", self.guest | {"email": "active@example.com"})
        with database(self.target) as db:
            db.execute("UPDATE customers SET last_seen = ? WHERE email_key = 'guest@example.com'",
                       (int(time.time()) - club.INACTIVE_SECONDS,))
            club.purge(db)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 2)
            club.purge(db, inactive_accounts=True)
            self.assertEqual([row[0] for row in db.execute("SELECT email_key FROM customers")], ["active@example.com"])

    def test_the_test_customer_on_the_page_can_sign_in(self):
        login = {"email": club.TEST_EMAIL, "password": club.TEST_PASSWORD}
        with urlopen(f"http://127.0.0.1:{self.server.server_port}/club?lang=da") as response:
            page = response.read().decode()
        for text in (*login.values(), "Testlogin", "Dette login er fælles."):
            self.assertIn(text, page)
        # Nobody can take the address before the first sign-in.
        self.assertIn("error", self.call("signup", login | {"name": "Someone", "password": "another password"}))
        # The account is shared by a class, so many sign-ins in a row are fine.
        for _ in range(12):
            session = self.call("login", login | {"password": f" {club.TEST_PASSWORD} "})["session"]
        account = self.call("me", session=session)
        self.assertEqual((account["name"], account["confirm"]), (club.TEST_NAME, False))
        self.assertIn("error", self.call("login", login | {"password": "wrong password"}))
        # Deleting it gives a fresh account at the next sign-in.
        self.assertEqual(self.call("delete", {"password": club.TEST_PASSWORD}, session), {})
        self.assertIn("session", self.call("login", login))
        self.assertEqual(self.count("customers"), 1)

    def test_the_test_customer_is_only_in_classroom_mode(self):
        self.server.classroom_demo = False
        with urlopen(f"http://127.0.0.1:{self.server.server_port}/club") as response:
            self.assertNotIn(club.TEST_EMAIL, response.read().decode())
        self.assertIn("error", self.call("login", {"email": club.TEST_EMAIL, "password": club.TEST_PASSWORD}))
        self.assertEqual(self.count("customers"), 0)

    def test_the_club_page_is_translated(self):
        with database(self.target) as db:
            terms = club.terms(db)
        for language in localization.LANGUAGES:
            with urlopen(f"http://127.0.0.1:{self.server.server_port}/club?lang={language}") as response:
                page = response.read().decode()
            self.assertIn(localization.translate(terms, language), page)
            if language != "en":
                self.assertNotIn(terms, page.split('<script type="application/json"')[0])
        with database(self.target) as db:
            self.assertIn("10% off the first order", chatbot_context(db))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class OrderCase(ServerCase):

    def setUp(self):
        window = order_window({"hours": [["11:00", "22:00"]] * 7, "lead": 25, "paused": False},
                              datetime(2026, 12, 9, 12, tzinfo=LOCAL_ZONE))
        stub = patch("app.operations.order_window", return_value=window)
        stub.start()
        self.addCleanup(stub.stop)
        super().setUp()

    def post(self, path, payload, headers=None, form=False):
        data = urlencode(payload).encode() if form else json.dumps(payload).encode()
        kind = "application/x-www-form-urlencoded" if form else "application/json"
        address = f"http://127.0.0.1:{self.server.server_port}{path}"
        try:
            return build_opener(NoRedirect).open(Request(address, data, {"Content-Type": kind} | (headers or {})), timeout=10)
        except HTTPError as error:
            return error

    def order(self, session="", number=1, **changes):
        payload = {"request_id": f"club-order-request-{number:04d}", "name": "Test Guest", "phone": "0912345678", "note": "",
                   "payment": "card", "items": {"diavola.regular.none": 2}} | changes
        with self.post("/api/orders", payload | ({"session": session} if session else {})) as response:
            return response.status, json.load(response)

    def reward(self):
        with database(self.target) as db:
            return tuple(db.execute("SELECT status, order_ref FROM rewards").fetchone())

    def admin(self, reference, *statuses):
        provision_admin(self.target, "", classroom_demo=True)
        with self.post("/admin/login", {"username": "Testadmin", "password": "admin123"}, form=True) as response:
            cookie = response.headers["Set-Cookie"].split(";")[0]
        with urlopen(Request(f"http://127.0.0.1:{self.server.server_port}/admin", headers={"Cookie": cookie})) as response:
            page = response.read().decode()
        csrf = re.search(r'name="csrf" value="([^"]+)"', page)[1]
        with database(self.target) as db:
            number = db.execute("SELECT id FROM orders WHERE reference = ?", (reference,)).fetchone()["id"]
        for status in statuses:
            with self.post("/admin/status", {"csrf": csrf, "order": number, "status": status}, {"Cookie": cookie}, True) as response:
                self.assertEqual(response.status, 303)
        return page


class SharedAccountTests(OrderCase):
    def test_the_test_customer_does_not_show_who_ordered(self):
        session = self.call("login", {"email": club.TEST_EMAIL, "password": club.TEST_PASSWORD})["session"]
        self.assertEqual(self.order(session, note="Ring the bell")[0], 201)
        account = self.call("me", session=session)
        self.assertEqual((account["phone"], len(account["orders"])), ("", 1))
        data = json.dumps(self.call("data", session=session))
        for detail in ("Test Guest", "0912345678", "Ring the bell"):
            self.assertNotIn(detail, data)
        self.assertIn("reference", data)


class DiscountTests(OrderCase):
    """Orders with the welcome discount. A regular Margherita is 139,000 VND and a Diavola 179,000 VND."""

    def member(self, email="guest@example.com"):
        session = self.call("signup", self.guest | {"email": email})["session"]
        return session, self.call("me", session=session)["rewards"][0]["id"]

    def test_the_discount_comes_off_the_food_before_delivery_and_gift_card(self):
        session, reward = self.member()
        with database(self.target) as db:
            token = gifts.purchase(db, {"request_key": "a" * 32, "amount": "100000"})
            code = db.execute("SELECT code FROM gift_cards WHERE token = ?", (token,)).fetchone()["code"]
        status, order = self.order(session, reward_id=reward, expected_discount=35800, fulfilment="delivery",
                                   delivery_address="1 Example Street, District 1", gift_code=code, expected_gift=100000)
        self.assertEqual((status, order["total"], order["discount_amount"], order["gift_amount"]),
                         (201, 358000 - 35800 + 30000, 35800, 100000))
        self.assertEqual(self.reward(), ("reserved", order["reference"]))
        with urlopen(f"http://127.0.0.1:{self.server.server_port}{order['receipt_url']}") as response:
            self.assertIn("<span>Welcome discount</span> <strong>−35.800 VND</strong>", response.read().decode())
        self.assertIn("−35.800 VND", self.admin(order["reference"]))
        with urlopen(Request(f"http://127.0.0.1:{self.server.server_port}/api/order-receipt",
                             json.dumps({"request_id": "club-order-request-0001"}).encode(),
                             {"Content-Type": "application/json"})) as response:
            self.assertEqual(json.load(response)["discount_amount"], 35800)
        account = self.call("me", session=session)
        self.assertEqual((account["phone"], account["rewards"]), ("0912345678", []))

    def test_limits_of_the_discount(self):
        def taken(kind, value, *items, maximum=None, dish=None, minimum=150000):
            return club.discount({"kind": kind, "value": value, "item_id": dish, "minimum": minimum, "maximum": maximum},
                                 [{"dish_id": name, "price": price, "quantity": count} for name, price, count in items])

        self.assertEqual([taken("percent", 10, ("pizza", total, 1), maximum=100000)
                          for total in (149999, 150000, 159999, 1000000, 2000000)], [0, 15000, 15999, 100000, 100000])
        self.assertEqual(taken("amount", 50000, ("cola", 30000, 1), minimum=0), 30000)
        pizza = ("pizza", 100000, 2)
        self.assertEqual(taken("item", 1, pizza, dish="cola"), 0)
        self.assertEqual(taken("item", 1, pizza, ("cola", 45000, 3), ("cola", 35000, 1), dish="cola"), 35000)
        self.assertEqual(taken("item", 1, ("cola", 35000, 1), dish="cola"), 0)

    def test_an_order_without_an_account_costs_the_same_as_before(self):
        self.assertEqual(self.order()[1]["total"], 358000)
        with database(self.target) as db:
            row = db.execute("SELECT customer_id, reward_id, discount_amount, discount_label FROM orders").fetchone()
        self.assertEqual(tuple(row), (None, None, 0, ""))

    def test_a_retry_returns_the_same_order(self):
        session, reward = self.member()
        fields = {"reward_id": reward, "expected_discount": 35800}
        first, second = self.order(session, **fields), self.order(session, **fields)
        self.assertEqual((first[0], second[0]), (201, 200))
        self.assertEqual(first[1], second[1])
        self.assertEqual(self.order(session)[1]["code"], "existing_order")

    def test_two_orders_at_once_cannot_share_the_discount(self):
        session, reward = self.member()
        with ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(lambda number: self.order(session, number, phone=f"091234567{number}", reward_id=reward,
                                                              expected_discount=35800), range(4)))
        self.assertEqual(sorted(status for status, _ in answers), [201, 409, 409, 409])
        self.assertEqual(self.count("orders"), 1)

    def test_refused_discounts_place_no_order(self):
        session, reward = self.member()
        other, _ = self.member("other@example.com")
        for person, change, expected in (
                ("", {}, 409), (other, {}, 409), (session, {"expected_discount": 35801}, 409),
                (session, {"items": {"margherita.regular.none": 1}, "expected_discount": 13900}, 409),
                (session, {"reward_id": True}, 400), (session, {"reward_id": "1"}, 400),
                (session, {"expected_discount": None}, 400), (session, {"reward_id": 9999}, 409)):
            with self.subTest(change=change):
                self.assertEqual(self.order(person, **{"reward_id": reward, "expected_discount": 35800} | change)[0], expected)
        with database(self.target) as db:
            db.execute("UPDATE rewards SET expires = ?", (int(time.time()),))
        self.assertEqual(self.order(session, reward_id=reward, expected_discount=35800)[0], 409)
        self.assertEqual(self.count("orders"), 0)

    def test_the_discount_is_for_a_first_order(self):
        self.assertEqual(self.order(phone="0912345678")[0], 201)
        session, reward = self.member()
        fields = {"reward_id": reward, "expected_discount": 35800}
        # The same number written with the country code.
        self.assertIn("first orders only", self.order(session, 2, phone="+84 912 345 678", **fields)[1]["error"])
        self.assertEqual(self.order(session, 3, phone="0987654321")[0], 201)
        self.assertEqual(self.call("me", session=session)["rewards"], [])
        self.assertIn("first orders only", self.order(session, 4, phone="0900000001", **fields)[1]["error"])

    def test_cancelling_gives_the_discount_back(self):
        session, reward = self.member()
        fields = {"reward_id": reward, "expected_discount": 35800}
        order = self.order(session, **fields)[1]
        with database(self.target) as db:
            db.execute("UPDATE rewards SET expires = 1")
        self.admin(order["reference"], "accepted", "cancelled")
        self.assertEqual(self.reward(), ("available", None))
        offered, = self.call("me", session=session)["rewards"]
        self.assertGreater(offered["expires"], time.time() + 23 * 3600)
        self.assertEqual(self.order(session, 2, **fields)[0], 201)

    def test_a_picked_up_order_uses_the_discount(self):
        session, reward = self.member()
        order = self.order(session, reward_id=reward, expected_discount=35800)[1]
        self.admin(order["reference"], "accepted", "ready", "completed")
        self.assertEqual(self.reward(), ("used", order["reference"]))
        with database(self.target) as db:
            club.release(db, order["reference"])
        self.assertEqual(self.reward(), ("used", order["reference"]))

    def test_a_cancelled_demo_payment_gives_the_discount_back(self):
        session, reward = self.member()
        fields = {"reward_id": reward, "expected_discount": 35800, "payment": "demo"}
        status, order = self.order(session, **fields)
        # Going back from the payment page offers the same discount, so the same order can be finished.
        self.assertEqual([entry["id"] for entry in self.call("me", session=session)["rewards"]], [reward])
        self.assertEqual(self.order(session, **fields), (200, order))
        with self.post("/payment", {"order": "club-order-request-0001", "decision": "cancel"}, form=True) as response:
            self.assertIn("betaling=afbrudt", response.headers["Location"])
        self.assertEqual(self.reward(), ("available", None))
        self.order(session, 2, **fields)
        with self.post("/payment", {"order": "club-order-request-0002", "decision": "pay"}, form=True):
            pass
        self.assertEqual(self.reward()[0], "reserved")
        self.assertEqual(self.call("me", session=session)["rewards"], [])

    def test_an_unfinished_demo_payment_gives_the_discount_back_after_15_minutes(self):
        session, reward = self.member()
        fields = {"reward_id": reward, "expected_discount": 35800}
        self.order(session, payment="qr", **fields)
        with database(self.target) as db:
            db.execute("UPDATE orders SET created = '2026-01-01 00:00:00'")
        self.assertEqual(self.order(session, 2, **fields)[0], 201)
        with self.post("/payment", {"order": "club-order-request-0001", "decision": "pay"}, form=True) as response:
            self.assertIn("betaling=afbrudt", response.headers["Location"])
        with database(self.target) as db:
            reference = db.execute("SELECT reference FROM orders WHERE request_id = 'club-order-request-0002'").fetchone()[0]
        self.assertEqual(self.reward(), ("reserved", reference))

    def test_an_expired_stripe_checkout_gives_the_discount_back(self):
        session, reward = self.member()
        order = self.order(session, reward_id=reward, expected_discount=35800)[1]
        with database(self.target) as db:
            db.execute("UPDATE orders SET payment = 'online'")
        self.server.stripe = ("key", "secret", "https://example.com")
        self.assertEqual(self.order(session, 2, reward_id=reward, expected_discount=35800, payment="online")[0], 400)
        event = {"type": "checkout.session.expired", "data": {"object": {"metadata": {"order_reference": order["reference"]}}}}
        with patch("app.payments.signed_event", return_value=event), self.post("/api/stripe-webhook", {}) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.reward(), ("available", None))

    def test_a_deleted_account_cannot_claim_the_discount_again(self):
        session, reward = self.member()
        fields = {"reward_id": reward, "expected_discount": 35800}
        order = self.order(session, **fields)[1]
        self.call("delete", {"password": self.guest["password"]}, session)
        session, reward = self.member()
        self.assertEqual(self.order(session, 2, **fields | {"reward_id": reward})[0], 409)
        self.admin(order["reference"], "cancelled")
        self.assertEqual(self.count("rewards"), 1)
        self.assertEqual(self.order(session, 2, **fields | {"reward_id": reward})[0], 201)


class WheelCase(OrderCase):
    wheel = 1

    def member(self, email="guest@example.com", confirm=True):
        session = self.call("signup", self.guest | {"email": email})["session"]
        if confirm:
            self.assertEqual(self.confirm(session), {})
        return session

    def confirm(self, session):
        link = self.call("me", session=session)["confirm_link"]
        return self.call("confirm", {"token": link.split("confirm=")[1]})

    def prize(self, position):
        with database(self.target) as db:
            return wheel.every_prize(db)[position]

    def win(self, session, position):
        with patch("club.wheel.pick", return_value=self.prize(position)):
            self.call("spin", session=session)
        reward, = self.call("me", session=session)["rewards"]
        return reward

    def admin_form(self, **changes):
        provision_admin(self.target, "", classroom_demo=True)
        with self.post("/admin/login", {"username": "Testadmin", "password": "admin123"}, form=True) as response:
            cookie = {"Cookie": response.headers["Set-Cookie"].split(";")[0]}
        address = f"http://127.0.0.1:{self.server.server_port}/admin/club"
        with urlopen(Request(address, headers=cookie)) as response:
            page = response.read().decode()
        fields = {name: value for name, value in re.findall(r'name="([a-z0-9]+)"[^>]*? value="([^"]*)"', page)}
        with self.post("/admin/club", {key: value for key, value in (fields | changes).items() if value is not None},
                       cookie, True) as response:
            return page, response.status, response.read().decode()


class WheelTests(WheelCase):
    def test_the_email_must_be_confirmed_before_the_spin(self):
        session = self.member(confirm=False)
        account = self.call("me", session=session)
        self.assertEqual((account["wheel"], account["rewards"]), ("confirm", []))
        self.assertEqual(self.call("spin", session=session), {"error": "Confirm your email before you spin the wheel."})
        self.assertEqual(self.confirm(session), {})
        self.assertEqual(self.call("me", session=session)["wheel"], "spin")
        self.assertIn("prize", self.call("spin", session=session))
        self.assertIsNone(self.call("me", session=session)["wheel"])

    def test_a_confirmation_link_works_once_and_expires(self):
        session = self.member(confirm=False)
        first = self.call("me", session=session)["confirm_link"].split("confirm=")[1]
        self.assertEqual(self.call("resend", session=session), {})
        gone = {"error": "This link has expired or was already used."}
        self.assertEqual(self.call("confirm", {"token": first}), gone)
        for token in ("", None, 5, "x" * 43):
            self.assertEqual(self.call("confirm", {"token": token}), gone)
        second = self.call("me", session=session)["confirm_link"].split("confirm=")[1]
        with database(self.target) as db:
            db.execute("UPDATE demo_mail SET expires = ?", (int(time.time()),))
        self.assertEqual(self.call("confirm", {"token": second}), gone)
        self.assertIsNone(self.call("me", session=session)["confirm_link"])
        self.call("resend", session=session)
        third = self.call("me", session=session)["confirm_link"].split("confirm=")[1]
        self.assertEqual(self.call("confirm", {"token": third}), {})
        self.assertEqual(self.call("confirm", {"token": third}), gone)

    def test_the_outbox_is_private(self):
        self.member(confirm=False)
        other = self.member("other@example.com", confirm=False)
        with database(self.target) as db:
            mine = db.execute("SELECT token FROM demo_mail ORDER BY id LIMIT 1").fetchone()["token"]
        self.assertNotIn(mine, json.dumps(self.call("me", session=other)))
        self.assertEqual(self.call("me"), {"signed_in": False})
        self.assertEqual(self.call("spin"), {"error": "Sign in to your account first."})

    def test_clicks_at_once_give_one_prize(self):
        session = self.member()
        with ThreadPoolExecutor(6) as pool:
            answers = list(pool.map(lambda _: self.call("spin", session=session), range(6)))
        self.assertEqual(len({answer["prize"] for answer in answers}), 1)
        self.assertEqual((self.count("wheel_spins"), self.count("rewards")), (1, 1))

    def test_prizes_follow_their_weights(self):
        with database(self.target) as db:
            prizes = wheel.on_offer(db)
        self.assertEqual([round(prize["chance"]) for prize in prizes], [50, 15, 20, 10, 5])
        rounds = 20000
        with patch("wheel.secrets.SystemRandom", return_value=random.Random(1)):
            won = Counter(wheel.pick(prizes)["id"] for _ in range(rounds))
        for prize in prizes:
            self.assertAlmostEqual(won[prize["id"]] / rounds, prize["chance"] / 100, delta=.01)

    def test_a_percentage_prize_is_taken_off_the_order(self):
        session = self.member()
        reward = self.win(session, 2)
        self.assertEqual((reward["source"], reward["value"]), ("wheel", 15))
        status, order = self.order(session, reward_id=reward["id"], expected_discount=53700)
        self.assertEqual((status, order["total"]), (201, 358000 - 53700))
        with urlopen(f"http://127.0.0.1:{self.server.server_port}{order['receipt_url']}") as response:
            self.assertIn("<span>Wheel prize</span> <strong>−53.700 VND</strong>", response.read().decode())

    def test_a_free_dish_must_be_in_the_cart(self):
        session = self.member()
        reward = self.win(session, 3)
        self.assertEqual((reward["item_id"], reward["item"]), ("tiramisu", "Tiramisu"))
        fields = {"reward_id": reward["id"], "expected_discount": 79000}
        self.assertEqual(self.order(session, **fields)[0], 409)
        with database(self.target) as db:
            db.execute("INSERT INTO sold_out VALUES ('tiramisu')")
        cart = {"diavola.regular.none": 1, "tiramisu": 2}
        self.assertEqual(self.order(session, 2, items=cart, **fields)[0], 409)
        with database(self.target) as db:
            db.execute("DELETE FROM sold_out")
        status, order = self.order(session, 3, items=cart, **fields)
        self.assertEqual((status, order["total"]), (201, 179000 + 79000))

    def test_an_account_with_the_fixed_discount_gets_no_spin(self):
        with database(self.target) as db:
            db.execute("UPDATE club_settings SET wheel = 0")
        session = self.member(confirm=False)
        with database(self.target) as db:
            db.execute("UPDATE club_settings SET wheel = 1")
            db.execute("UPDATE customers SET verified_at = 'now'")
        account = self.call("me", session=session)
        self.assertEqual((account["wheel"], account["rewards"][0]["source"]), (None, "welcome"))
        self.assertIn("error", self.call("spin", session=session))
        self.assertEqual(self.count("rewards"), 1)

    def test_turning_the_wheel_off_gives_waiting_customers_the_fixed_discount(self):
        session = self.member()
        self.admin_form(wheel=None)
        self.assertEqual(self.call("me", session=session)["rewards"][0]["value"], club.WELCOME)
        with urlopen(f"http://127.0.0.1:{self.server.server_port}/") as response:
            self.assertIn("Get 10% off your first order", response.read().decode())

    def test_an_order_without_a_prize_ends_the_spin(self):
        session = self.member()
        self.assertEqual(self.order(session)[0], 201)
        self.assertIsNone(self.call("me", session=session)["wheel"])
        self.assertIn("error", self.call("spin", session=session))

    def test_a_new_account_with_the_same_email_gets_the_same_prize(self):
        session = self.member()
        self.win(session, 0)
        self.call("delete", {"password": self.guest["password"]}, session)
        self.assertEqual((self.count("customers"), self.count("rewards"), self.count("demo_mail")), (0, 0, 0))
        session = self.member("guest+again@example.com")
        self.assertEqual(self.win(session, 4)["value"], 10)
        self.call("delete", {"password": self.guest["password"]}, session)
        with database(self.target) as db:
            db.execute("UPDATE wheel_spins SET created = 0")
            club.purge(db)
        self.assertEqual(self.count("wheel_spins"), 0)

    def test_admin_changes_the_chances(self):
        self.member(confirm=False)
        ids = [self.prize(position)["id"] for position in range(5)]
        page, status, _ = self.admin_form(minimum="200000", days="7", **{f"weight{ids[0]}": "0", f"weight{ids[4]}": "55"})
        self.assertEqual(status, 303)
        self.assertIn("50.0 %", page)
        self.assertIn("g•••@example.com", page)
        self.assertNotIn("guest@example.com", page)
        with database(self.target) as db:
            self.assertEqual([(prize["value"], round(prize["chance"])) for prize in wheel.on_offer(db)],
                             [(1, 15), (15, 20), (1, 10), (20, 55)])
            self.assertIn("Valid for 7 days on orders of at least 200.000 VND", club.terms(db))
            self.assertIn("Free Tiramisu (10% chance)", chatbot_context(db))

    def test_admin_refuses_invalid_settings(self):
        ids = [self.prize(position)["id"] for position in range(5)]
        for changes in ({"days": "0"}, {"maximum": "0"}, {"minimum": "-1"}, {f"weight{ids[0]}": "1001"}, {f"weight{ids[0]}": "1.5"},
                        {f"weight{ids[0]}": None}, {f"weight{key}": "0" for key in ids}):
            with self.subTest(changes=changes):
                _, status, answer = self.admin_form(**changes)
                self.assertEqual(status, 400)
                self.assertIn('class="error"', answer)
                self.server.attempts.clear()
        with database(self.target) as db:
            self.assertEqual(wheel.settings(db), wheel.DEFAULTS)
        with self.post("/admin/club", {"days": "1"}, form=True) as response:
            self.assertEqual(response.status, 403)
        with urlopen(f"http://127.0.0.1:{self.server.server_port}/admin/club") as response:
            self.assertTrue(response.url.endswith("/admin/login"))

    def test_the_front_page_invites_guests_only_while_the_wheel_is_on(self):
        def front():
            with urlopen(f"http://127.0.0.1:{self.server.server_port}/?lang=da") as response:
                return response.read().decode()

        self.assertIn(">Bliv medlem, og drej hjulet</h2>", front())
        self.assertIn("&quot;Sodavand&quot;", front())
        with database(self.target) as db:
            db.execute("UPDATE club_settings SET wheel = 0")
        self.server.forget_pages()  # As when staff save the club settings.
        self.assertNotIn('id="club-popup"', front())

    def test_the_wheel_is_translated(self):
        for language, text in (("da", "Drej hjulet, og spar på din første ordre"), ("de", "Am Rad drehen und bei der ersten Bestellung sparen")):
            with urlopen(f"http://127.0.0.1:{self.server.server_port}/?lang={language}") as response:
                self.assertIn(text, response.read().decode().split('<script type="application/json"')[0])
        self.assertEqual(localization.translate("Free Tiramisu", "da"), "Gratis Tiramisu")


class NewsletterTests(WheelCase):
    letter = {"subject": "Winter <menu>", "body": "New pizza.\nSee you soon."}

    def join(self, email="guest@example.com", confirm=True, **fields):
        session = self.call("signup", self.guest | {"email": email} | fields)["session"]
        if confirm:
            self.assertEqual(self.confirm(session), {})
        return session

    def answers(self):
        with database(self.target) as db:
            return [tuple(row) for row in db.execute("SELECT granted, wording, language, source FROM consent_events ORDER BY id")]

    def publish(self, number=1, **changes):
        with database(self.target) as db:
            newsletter.send(db, self.letter | {"request_key": f"{number:032x}"} | changes)

    def test_every_answer_is_kept_with_its_wording(self):
        session = self.call("signup", self.guest | {"newsletter": "1"}, query="?lang=da")["session"]
        self.assertTrue(self.call("me", session=session)["newsletter"])
        for granted in (True, False, False, True):
            self.assertEqual(self.call("newsletter", {"granted": granted}, session), {})
        danish = localization.translate(newsletter.CONSENT, "da")
        self.assertIn("trække mit samtykke tilbage", danish)
        self.assertEqual(self.answers(), [(1, danish, "da", "signup"), (0, "Unsubscribe", "en", "account"),
                                          (1, newsletter.CONSENT, "en", "account")])
        self.assertIn("error", self.call("newsletter", {"granted": "yes"}, session))
        self.assertIn("error", self.call("newsletter", {"granted": True}))

    def test_the_newsletter_is_never_a_condition(self):
        session = self.join()
        self.assertFalse(self.call("me", session=session)["newsletter"])
        self.assertEqual(self.answers()[0][0], 0)
        self.assertIn("prize", self.call("spin", session=session))
        with urlopen(f"http://127.0.0.1:{self.server.server_port}/club") as response:
            field = re.search(r'<input type="checkbox" name="newsletter"[^>]*>', response.read().decode())[0]
        self.assertNotIn("checked", field)
        self.assertNotIn("required", field)

    def test_only_confirmed_customers_with_a_yes_get_it(self):
        yes = self.join(newsletter="1")
        no = self.join("no@example.com")
        unconfirmed = self.join("unconfirmed@example.com", confirm=False, newsletter="1")
        withdrawn = self.join("withdrawn@example.com", newsletter="1")
        self.call("newsletter", {"granted": False}, withdrawn)
        self.publish()
        self.publish()
        self.assertEqual([len(self.call("me", session=session)["inbox"]) for session in (yes, no, unconfirmed, withdrawn)], [1, 0, 0, 0])
        self.assertEqual((self.count("newsletters"), self.count("newsletter_mail")), (1, 1))

    def test_the_link_unsubscribes_with_a_button_and_keeps_the_prize(self):
        session = self.join(newsletter="1")
        self.win(session, 0)
        self.publish()
        link = self.call("me", session=session)["inbox"][0]["unsubscribe"]
        with urlopen(f"http://127.0.0.1:{self.server.server_port}{link}") as response:
            self.assertIn('method="post" action="/unsubscribe"', response.read().decode())
            # With "no-referrer" the browser sends "Origin: null", and the button is refused.
            self.assertEqual(response.headers["Referrer-Policy"], "same-origin")
        self.assertTrue(self.call("me", session=session)["newsletter"])
        for _ in range(2):
            with self.post("/unsubscribe", {"mail": link.split("mail=")[1]}, form=True) as response:
                self.assertIn("You are unsubscribed", response.read().decode())
        account = self.call("me", session=session)
        self.assertEqual((account["newsletter"], len(account["rewards"])), (False, 1))
        self.assertEqual([answer[3] for answer in self.answers()], ["signup", "link"])
        self.assertRaises(ValueError, self.publish, 2)
        with self.post("/unsubscribe", {"mail": "unknown"}, form=True) as response:
            self.assertIn("no longer valid", response.read().decode())

    def test_admin_previews_and_sends(self):
        session = self.join(newsletter="1")
        provision_admin(self.target, "", classroom_demo=True)
        with self.post("/admin/login", {"username": "Testadmin", "password": "admin123"}, form=True) as response:
            cookie = {"Cookie": response.headers["Set-Cookie"].split(";")[0]}
        with urlopen(Request(f"http://127.0.0.1:{self.server.server_port}/admin/newsletter", headers=cookie)) as response:
            csrf = {"csrf": re.search(r'name="csrf" value="([^"]+)"', response.read().decode())[1]}
        with self.post("/admin/newsletter", self.letter | csrf | {"action": "preview"}, cookie, True) as response:
            page = response.read().decode()
        self.assertIn("[ADV] Winter &lt;menu&gt;", page)
        self.assertNotIn("<menu>", page)
        self.assertEqual(self.count("newsletters"), 0)
        key = {"request_key": re.search(r'name="request_key" value="([^"]+)"', page)[1]}
        for _ in range(2):
            with self.post("/admin/newsletter", self.letter | csrf | key | {"action": "send"}, cookie, True) as response:
                self.assertEqual(response.status, 303)
        mail, = self.call("me", session=session)["inbox"]
        self.assertEqual((mail["subject"], mail["body"]), ("Winter <menu>", "New pizza.\nSee you soon."))
        for change in ({"subject": " "}, {"subject": "x" * 101}, {"body": ""}, {"body": "x" * 1501}, {"request_key": "short"}):
            with self.post("/admin/newsletter", self.letter | csrf | key | {"action": "send"} | change, cookie, True) as response:
                self.assertEqual(response.status, 400)
        with self.post("/admin/newsletter", self.letter | {"action": "send"}, form=True) as response:
            self.assertEqual(response.status, 403)

    def test_customers_download_their_own_data(self):
        session = self.join(newsletter="1")
        self.order(session, note="No onions")
        self.join("other@example.com")
        self.publish()
        data = self.call("data", session=session)
        self.assertEqual((data["account"]["email"], data["orders"][0]["note"], len(data["newsletters"])),
                         ("guest@example.com", "No onions", 1))
        text = json.dumps(data)
        for secret in ("other@example.com", "digest", "salt", "token", "unsubscribe?"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.call("data"), {"error": "Sign in to your account first."})

    def test_deleting_the_account_removes_the_answers_and_mails(self):
        session = self.join(newsletter="1")
        self.publish()
        self.call("delete", {"password": self.guest["password"]}, session)
        self.assertEqual((self.count("consent_events"), self.count("newsletter_mail")), (0, 0))

    def test_the_privacy_page_is_translated(self):
        for language in localization.LANGUAGES:
            with urlopen(f"http://127.0.0.1:{self.server.server_port}/privacy?lang={language}") as response:
                page = response.read().decode().split('<script type="application/json"')[0]
            for title, lines in privacy.SECTIONS:
                for text in (title, *lines):
                    text = text.replace("used for two years", "used for 90 days")
                    self.assertIn(localization.translate(text, language), page)
                    if language != "en":
                        self.assertNotEqual(localization.translate(text, language), text)


class LoyaltyTests(OrderCase):
    def member(self, **changes):
        return self.call("signup", self.guest | changes)["session"]

    def give_points(self, balance):
        with database(self.target) as db:
            db.execute("UPDATE customers SET points = ?", (balance,))

    def set_birthday(self, session, days=0):
        day = datetime.now(LOCAL_ZONE).date() + timedelta(days=days)
        return self.call("birthday", {"month": day.month, "day": day.day}, session)

    def test_a_picked_up_order_gives_points_once(self):
        session = self.member()
        # Two pizzas cost 358.000 and the welcome discount takes 35.800 off.
        reward, = self.call("me", session=session)["rewards"]
        reference = self.order(session, reward_id=reward["id"], expected_discount=35800)[1]["reference"]
        self.admin(reference, "accepted", "ready")
        self.assertEqual(self.call("me", session=session)["points"]["balance"], 0)
        self.admin(reference, "completed")
        with database(self.target) as db:
            points.earn(db, reference)
        account = self.call("me", session=session)
        self.assertEqual(account["points"]["balance"], 32)
        self.assertEqual([(event["change"], event["order_ref"]) for event in account["points"]["history"]], [(32, reference)])

    def test_delivery_and_guest_orders_give_no_points(self):
        session = self.member()
        reference = self.order(session)[1]["reference"]
        with database(self.target) as db:
            db.execute("UPDATE orders SET total = total + 25000, delivery_fee = 25000 WHERE reference = ?", (reference,))
        self.admin(reference, "accepted", "ready", "completed")
        guest = self.order(number=2)[1]["reference"]
        self.admin(guest, "accepted", "ready", "completed")
        self.assertEqual(self.call("me", session=session)["points"]["balance"], 35)
        self.assertEqual(self.count("point_events"), 1)

    def test_points_become_a_discount_and_the_balance_stays_positive(self):
        session = self.member()
        self.give_points(99)
        self.assertEqual(self.call("exchange", {"points": 99}, session), {"error": "You do not have enough points yet."})
        self.give_points(150)
        with ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(lambda _: self.call("exchange", {"points": 150}, session), range(4)))
        self.assertEqual(sum("error" not in answer for answer in answers), 1)
        account = self.call("me", session=session)
        self.assertEqual(account["points"]["balance"], 50)
        reward = next(entry for entry in account["rewards"] if entry["source"] == "points")
        self.assertEqual((reward["kind"], reward["value"]), ("amount", 50000))
        status, result = self.order(session, reward_id=reward["id"], expected_discount=50000)
        self.assertEqual((status, result["total"]), (201, 308000))
        with database(self.target) as db:
            self.assertFalse(points.add(db, db.execute("SELECT id FROM customers").fetchone()["id"], "x", "exchange", -51))

    def test_the_birthday_gift_comes_once_a_year(self):
        session = self.member()
        self.assertEqual(self.set_birthday(session, days=7), {})
        rewards = self.call("me", session=session)["rewards"]
        gift, = [entry for entry in rewards if entry["source"] == "birthday"]
        self.assertEqual((gift["kind"], gift["item_id"]), ("item", "tiramisu"))
        last = datetime.fromtimestamp(gift["expires"] - 1, LOCAL_ZONE).date()
        self.assertEqual(last, datetime.now(LOCAL_ZONE).date() + timedelta(days=14))
        with database(self.target) as db:
            db.execute("DELETE FROM rewards WHERE source = 'birthday'")
        self.assertNotIn("birthday", [entry["source"] for entry in self.call("me", session=session)["rewards"]])
        self.assertEqual(self.set_birthday(session), {"error": "You can change your birthday once a year."})
        self.assertEqual(self.call("birthday", {"month": None, "day": None}, session), {})
        self.assertEqual(self.set_birthday(session), {"error": "You can change your birthday once a year."})

    def test_no_gift_outside_the_birthday_period_or_for_bad_dates(self):
        session = self.member()
        for form in ({"month": 2, "day": 30}, {"month": 13, "day": 1}, {"month": "5", "day": 1}, {"month": 5}, {"month": True, "day": 1}):
            with self.subTest(form=form):
                self.assertEqual(self.call("birthday", form, session), {"error": "Choose a valid day and month."})
        self.assertEqual(self.set_birthday(session, days=8), {})
        self.assertEqual([entry["source"] for entry in self.call("me", session=session)["rewards"]], ["welcome"])
        self.assertEqual(birthday.closing(2, 29, date(2027, 3, 7)), date(2027, 3, 7))
        self.assertEqual(birthday.closing(1, 2, date(2026, 12, 28)), date(2027, 1, 9))
        self.assertEqual(birthday.closing(12, 30, date(2027, 1, 6)), date(2027, 1, 6))
        self.assertIsNone(birthday.closing(12, 30, date(2027, 1, 7)))

    def test_a_phone_number_gets_one_birthday_gift_a_year(self):
        for number, email in enumerate(("one@example.com", "two@example.com"), 1):
            session = self.member(email=email)
            self.set_birthday(session)
            gift = next(entry for entry in self.call("me", session=session)["rewards"] if entry["source"] == "birthday")
            status, result = self.order(session, number=number, items={"tiramisu": 1, "diavola.regular.none": 2},
                                        reward_id=gift["id"], expected_discount=self.price("tiramisu"))
            self.assertEqual(status, 201 if number == 1 else 409, result)

    def price(self, dish):
        with database(self.target) as db:
            return catalog.load(db)[dish]["price"]

    def test_the_account_lists_earlier_orders(self):
        session = self.member()
        first = self.order(session)[1]["reference"]
        second = self.order(session, number=2, items={"tiramisu": 1})[1]["reference"]
        orders = self.call("me", session=session, query="?lang=da")["orders"]
        self.assertEqual([entry["reference"] for entry in orders], [second, first])
        self.assertEqual([(item["id"], item["quantity"]) for item in orders[1]["items"]], [("diavola.regular.none", 2)])
        self.admin(first, "cancelled")
        self.assertEqual([entry["reference"] for entry in self.call("me", session=session)["orders"]], [second])

    def test_the_data_download_holds_points_and_birthday(self):
        session = self.member()
        self.set_birthday(session, days=30)
        data = self.call("data", session=session)
        self.assertEqual((data["points"], data["point_events"]), (0, []))
        self.assertIsNotNone(data["birthday"]["day"])


if __name__ == "__main__":
    unittest.main()
