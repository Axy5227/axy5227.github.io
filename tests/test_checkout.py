"""Regression checks for order recovery and online payment."""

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

from app import MENU, RestaurantServer, database, initialize, kitchen_order_line
import menu_options
from operations import LOCAL_ZONE, hours_for, order_window, pickup_slots, settings, update_special_hours
import catalog
import gifts
import location
import payments
import order_tracking


STRIPE = ("test-secret", "test-webhook", "https://example.com")


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "orders.sqlite3"
        initialize(self.db_path)
        settings = {"hours": [["11:00", "22:00"]] * 7, "lead": 25, "paused": False}
        frozen = datetime(2026, 12, 9, 12, tzinfo=LOCAL_ZONE)
        for target, value in (("app.operations.order_window", order_window(settings, frozen)),
                              ("payments.configuration", STRIPE)):
            stub = patch(target, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)
        server = RestaurantServer(("127.0.0.1", 0), self.db_path, False, True)
        self.addCleanup(server.server_close)
        self.server_url = f"http://127.0.0.1:{server.server_port}"
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.order = {
            "request_id": "test-checkout-request-1234567890",
            "name": "Test Customer", "phone": "0912345678", "note": "",
            "payment": "card", "items": {"margherita.large.mozzarella": 1},
        }

    def request(self, path, payload=None, *, form=False, headers=None):
        fields = dict(headers or {})
        data = None
        if payload is not None:
            fields["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
            data = (urlencode(payload) if form else json.dumps(payload)).encode()
        try:
            return urlopen(Request(self.server_url + path, data=data, headers=fields), timeout=5)
        except HTTPError as error:
            return error

    def test_edited_retry_keeps_original_order(self):
        with self.request("/api/orders", self.order) as first:
            self.assertEqual(first.status, 201)
            original = json.load(first)
        for retry, expected in ((self.order, 200), ({**self.order, "note": "Changed"}, 409)):
            with self.request("/api/orders", retry) as response:
                self.assertEqual(response.status, expected)
        with self.request("/api/order-receipt", {"request_id": self.order["request_id"]}) as recovered:
            self.assertEqual(json.load(recovered), original)
        with database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT note FROM orders").fetchall()[0][0], "")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)

    def test_delivery_adds_fee_checks_address_and_minimum(self):
        with self.request("/api/orders", self.order) as response:
            food = json.load(response)["total"]
        with database(self.db_path) as db:
            db.execute("DELETE FROM orders")
            db.execute("UPDATE shop_settings SET delivery_minimum = ?", (food + 1,))
            db.commit()
        with self.request("/api/order-window") as response:
            self.assertEqual(json.load(response)["delivery"],
                             {"enabled": True, "fee": 30000, "minimum": food + 1, "minutes": 25})
        delivery = {**self.order, "fulfilment": "delivery", "delivery_address": "12 Ly Tu Trong, District 1"}
        for order, message in (({**delivery, "delivery_address": "Here"}, "street, number and district"),
                               (delivery, "at least")):
            with self.request("/api/orders", order) as response:
                self.assertEqual(response.status, 409)
                self.assertIn(message, json.load(response)["error"])
        with database(self.db_path) as db:
            db.execute("UPDATE shop_settings SET delivery_minimum = ?", (food,))
            db.commit()
        with self.request("/api/orders", {**delivery, "expected_total": food}) as response:
            self.assertEqual(response.status, 201)
            result = json.load(response)
        self.assertEqual((result["total"], result["fulfilment"], result["delivery_fee"]), (food + 30000, "delivery", 30000))
        pickup = datetime.fromisoformat(result["pickup_at"])
        self.assertEqual((datetime.fromisoformat(result["arrives_at"]) - pickup).total_seconds(), 25 * 60)
        with database(self.db_path) as db:
            row = db.execute("SELECT fulfilment, delivery_address, delivery_fee, paid FROM orders").fetchone()
            self.assertEqual(tuple(row), ("delivery", "12 Ly Tu Trong, District 1", 30000, 0))
        with self.request(result["receipt_url"]) as response:
            receipt = response.read().decode()
        for text in ("Estimated delivery", "12 Ly Tu Trong, District 1", "Delivery fee", "Card on delivery"):
            self.assertIn(text, receipt)
        with database(self.db_path) as db:
            db.execute("UPDATE shop_settings SET delivery_enabled = 0")
            db.commit()
        with self.request("/api/orders", {**delivery, "request_id": "test-delivery-closed-1234567890"}) as response:
            self.assertEqual(response.status, 409)
            self.assertIn("Choose pickup instead", json.load(response)["error"])

    def test_meal_deals_reprice_choices_and_check_included_items(self):
        selection = "family-pizza-box.garden.funghi.margherita.lemon.water"
        order = {**self.order, "items": {selection: 1}}
        with database(self.db_path) as db:
            db.execute("INSERT INTO sold_out VALUES ('focaccia')")
            db.commit()
        with self.request("/api/menu") as response:
            menu = {item["id"]: item for item in json.load(response)}
            self.assertFalse(menu["family-pizza-box"]["available"])
            self.assertTrue(menu["pizza-for-two"]["available"])
        with self.request("/api/orders", order) as response:
            self.assertEqual(response.status, 409)
        with database(self.db_path) as db:
            db.execute("DELETE FROM sold_out WHERE item_id = 'focaccia'")
            db.commit()
        with self.request("/api/orders", order) as response:
            self.assertEqual(response.status, 201)
            self.assertEqual(json.load(response)["total"], 583000)

    def test_scheduled_pickup_and_private_receipt_follow_status(self):
        config = {"hours": [None, *([["11:00", "22:00"]] * 6)], "lead": 25, "paused": False}
        instant = datetime(2026, 12, 13, 22, tzinfo=LOCAL_ZONE)
        slots = pickup_slots(config, instant)
        first = "2026-12-15T11:30:00+07:00"
        self.assertEqual(slots[0], first)
        self.assertEqual(pickup_slots({**config, "paused": True}, instant), [])
        with patch("app.operations.pickup_slots", return_value=slots):
            with self.request("/api/orders", {**self.order, "pickup_at": "2026-12-14T11:30:00+07:00"}) as response:
                self.assertEqual(response.status, 409)
                self.assertEqual(json.load(response)["code"], "pickup_unavailable")
            with self.request("/api/orders", {**self.order, "pickup_at": first}) as response:
                self.assertEqual(response.status, 201)
                order = json.load(response)
            with self.request("/api/orders", {**self.order, "pickup_at": slots[1]}) as response:
                self.assertEqual(response.status, 409)
                self.assertEqual(json.load(response)["code"], "existing_order")
        self.assertEqual(order["pickup_at"], first)
        with self.request("/order-status?receipt=" + self.order["request_id"]) as response:
            self.assertEqual(response.status, 404)
        with self.request(order["receipt_url"]) as response:
            page = response.read().decode()
            self.assertIn("Received", page)
            self.assertNotIn(self.order["phone"], page)
            self.assertNotIn(self.order["name"], page)
        with database(self.db_path) as db:
            db.execute("UPDATE orders SET status = 'ready' WHERE reference = ?", (order["reference"],))
            db.commit()
        with self.request(order["receipt_url"]) as response:
            self.assertIn("Ready for pickup", response.read().decode())

    def test_capacity_is_shared_under_concurrent_checkout(self):
        slot = "2026-12-09T12:15:00+07:00"
        next_slot = "2026-12-09T12:30:00+07:00"
        window = order_window({"hours": [["11:00", "22:00"]] * 7, "lead": 16, "paused": False},
                              datetime(2026, 12, 9, 12, tzinfo=LOCAL_ZONE))
        with database(self.db_path) as db:
            db.execute("UPDATE shop_settings SET capacity = 1")
        def place(number):
            data = {**self.order, "request_id": f"capacity-checkout-request-{number:04d}", "pickup_at": slot}
            with self.request("/api/orders", data) as response:
                return response.status
        with patch("app.operations.pickup_slots", return_value=[slot, next_slot]), patch("app.operations.order_window", return_value=window):
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(place, range(2))), [201, 409])
            with self.request("/api/order-window") as response:
                available = json.load(response)
                self.assertNotIn(slot, available["scheduled_slots"])
                self.assertEqual(available["pickup_at"], next_slot)
            with database(self.db_path) as db:
                db.execute("UPDATE orders SET status = 'cancelled'")
            with self.request("/api/order-window") as response:
                self.assertIn(slot, json.load(response)["scheduled_slots"])

    def test_custom_categories_and_dishes_remain_orderable_after_moving(self):
        with database(self.db_path) as db:
            category = catalog.add_category(db, "  Lunch   Specials  ")
            self.assertEqual(category, "Lunch Specials")
            with self.assertRaisesRegex(ValueError, "already exists"):
                catalog.add_category(db, "lunch specials")
            with self.assertRaisesRegex(ValueError, "already exists"):
                catalog.add_category(db, "pizza")
            form = {"create_id": "a" * 24, "name": "Lunch focaccia", "description": "Tomato and herbs.",
                    "price": "49000", "category": category}
            key = catalog.create_dish(db, form)
            self.assertEqual(catalog.create_dish(db, form), key)
            with self.assertRaisesRegex(ValueError, "Choose a category"):
                catalog.update(db, {**form, "item": key, "category": "Missing"})
            catalog.update(db, {**form, "item": key, "category": "Sides"})
            catalog.update(db, {"item": "vand", "name": MENU["vand"]["name"],
                                      "description": MENU["vand"]["description"], "price": "35000",
                                      "category": category})
        with self.request("/api/menu") as response:
            menu = {item["id"]: item for item in json.load(response)}
        self.assertEqual(menu[key]["category"], "Sides")
        self.assertEqual(menu["vand"]["category"], category)
        with self.request("/api/orders", {**self.order, "items": {key: 2}}) as response:
            self.assertEqual(response.status, 201)
            self.assertEqual(json.load(response)["total"], 98000)

    def test_menu_override_is_persistent_and_old_total_is_rejected(self):
        with database(self.db_path) as db:
            catalog.update(db, {"item": "margherita", "name": "House Margherita",
                                      "description": "Tomato and cheese.", "price": "145000", "allergens": "Wheat, Milk"})
        with self.request("/api/menu") as response:
            item = next(value for value in json.load(response) if value["id"] == "margherita")
            self.assertEqual(item["name"], "House Margherita")
            self.assertEqual(item["price"], 145000)
        with self.request("/api/orders", {**self.order, "expected_total": 209000}) as response:
            self.assertEqual(response.status, 409)
            self.assertEqual(json.load(response)["code"], "price_changed")
        with self.request("/api/orders", {**self.order, "expected_total": 215000}) as response:
            self.assertEqual(json.load(response)["total"], 215000)

    def test_special_hours_override_regular_slots(self):
        instant = datetime(2026, 12, 9, 10, tzinfo=LOCAL_ZONE)
        with database(self.db_path) as db:
            update_special_hours(db, {"date": "2026-12-09", "from": "17:00", "to": "18:00"})
            update_special_hours(db, {"date": "2026-12-10", "closed": "1"})
            config = settings(db)
        self.assertEqual(hours_for(config, instant), ["17:00", "18:00"])
        slots = pickup_slots(config, instant)
        self.assertEqual(slots[0], "2026-12-09T17:30:00+07:00")
        self.assertTrue(all(not slot.startswith("2026-12-10") for slot in slots))

    def test_saved_location_is_shown_on_menu_and_order_confirmation(self):
        details = {"address": "17 Test Lane", "map_url": "https://maps.example.test/restaurant",
                   "phone": "+84 28 1234 5678", "parking": "Use the courtyard."}
        with database(self.db_path) as db:
            location.save(db, details)
            with self.assertRaises(ValueError):
                location.save(db, {**details, "map_url": "/relative-path"})
        with self.request("/") as response:
            page = response.read().decode()
            self.assertIn("17 Test Lane", page)
            self.assertIn("Use the courtyard.", page)
            self.assertIn('href="tel:+842812345678"', page)
        with self.request("/api/orders", self.order) as response:
            order = json.load(response)
            self.assertEqual(order["location"]["address"], "17 Test Lane")
        with self.request(order["receipt_url"]) as response:
            self.assertIn("https://maps.example.test/restaurant", response.read().decode())

    def test_gift_purchase_order_debit_and_cancellation_history(self):
        key = "a" * 32
        purchase = {"request_key": key, "amount": "250000"}
        with self.request("/gift-cards", purchase, form=True) as receipt:
            self.assertIn("Write down this code.", receipt.read().decode())
            url = receipt.url
        with self.request("/gift-cards", purchase, form=True) as retry:
            self.assertEqual(retry.url, url)
        with database(self.db_path) as db:
            card = db.execute("SELECT * FROM gift_cards").fetchone()
        with self.request("/api/gift-preview", {"code": card["code"], "total": 209000}) as preview:
            self.assertEqual(json.load(preview), {"credit": 209000, "due": 0})
        order = {**self.order, "gift_code": card["code"], "expected_gift": 209000}
        with self.request("/api/orders", order) as created:
            booked = json.load(created)
            self.assertEqual(booked["gift_amount"], 209000)
        with self.request("/api/orders", order) as replay:
            self.assertEqual(replay.status, 200)
        with database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT balance FROM gift_cards").fetchone()[0], 41000)
            gifts.return_order_credit(db, booked["reference"])
            gifts.return_order_credit(db, booked["reference"])
            rows = db.execute("SELECT amount, before_balance, after_balance FROM gift_events ORDER BY id").fetchall()
            self.assertEqual([tuple(row) for row in rows],
                             [(250000, 0, 250000), (209000, 250000, 41000), (209000, 41000, 250000)])

    def test_staff_redemption_cannot_overdraw_and_is_idempotent(self):
        with database(self.db_path) as db:
            gifts.purchase(db, {"request_key": "a" * 32, "amount": "100000"})
            key = db.execute("SELECT code FROM gift_cards").fetchone()[0]
            form = {"request_key": "b" * 32, "code": key, "amount": "80000"}
            self.assertEqual(gifts.redeem(db, form), gifts.redeem(db, form))
            with self.assertRaises(ValueError):
                gifts.redeem(db, {**form, "request_key": "c" * 32})
            self.assertEqual(db.execute("SELECT balance FROM gift_cards").fetchone()[0], 20000)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gift_events").fetchone()[0], 2)

    def test_checkout_memory_requires_opt_in_browser_and_matching_phone(self):
        with self.request("/api/customer-memory/prepare", {}) as response:
            cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        browser = {"Cookie": cookie}
        with self.request("/api/orders", self.order, headers=browser) as response:
            self.assertEqual(response.status, 201)
        lookup = {"phone": "0912345678"}
        with self.request("/api/customer-memory/lookup", lookup, headers=browser) as response:
            self.assertIsNone(json.load(response)["name"])
        remembered = {**self.order, "request_id": "remember-checkout-test-1234567890", "remember_checkout": True}
        with self.request("/api/orders", remembered, headers=browser) as response:
            self.assertEqual(response.status, 201)
        with self.request("/api/customer-memory/lookup", lookup) as response:
            self.assertIsNone(json.load(response)["name"])
        with self.request("/api/customer-memory/lookup", {"phone": "0987654321"}, headers=browser) as response:
            self.assertIsNone(json.load(response)["name"])
        with self.request("/api/customer-memory/lookup", {"phone": "+84 912 345 678"}, headers=browser) as response:
            self.assertEqual(json.load(response)["name"], self.order["name"])
        with self.request("/api/customer-memory/forget", {}, headers=browser) as response:
            self.assertIn("Max-Age=0", response.headers["Set-Cookie"])
        with self.request("/api/customer-memory/lookup", lookup, headers=browser) as response:
            self.assertIsNone(json.load(response)["name"])
        with database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM checkout_profiles").fetchone()[0], 0)

    def test_checkout_memory_waits_for_demo_payment(self):
        with self.request("/api/customer-memory/prepare", {}) as response:
            browser = {"Cookie": response.headers["Set-Cookie"].split(";", 1)[0]}
        with self.request("/api/orders", {**self.order, "payment": "qr", "remember_checkout": True},
                          headers=browser) as response:
            self.assertEqual(response.status, 201)
        with self.request("/api/customer-memory", headers=browser) as response:
            self.assertFalse(json.load(response)["saved"])
        with self.request("/payment", {"order": self.order["request_id"], "decision": "pay"},
                          form=True, headers=browser) as response:
            self.assertIn("order-status", response.url)
        with self.request("/api/customer-memory", headers=browser) as response:
            self.assertTrue(json.load(response)["saved"])

    def test_checkout_memory_works_when_the_proxy_drops_the_cookie(self):
        with self.request("/api/customer-memory/prepare", {}) as response:
            browser = {"browser": json.load(response)["browser"]}
        with self.request("/api/orders", {**self.order, "remember_checkout": True, **browser}) as response:
            self.assertEqual(response.status, 201)
        lookup = {"phone": "0912345678", **browser}
        with self.request("/api/customer-memory/lookup", lookup) as response:
            self.assertEqual(json.load(response)["name"], self.order["name"])
        with self.request("/api/customer-memory/status", browser) as response:
            self.assertEqual(json.load(response), {"saved": True, "can_forget": True})
        with self.request("/api/customer-memory/forget", browser):
            pass
        with self.request("/api/customer-memory/lookup", lookup) as response:
            self.assertIsNone(json.load(response)["name"])

    def test_demo_tracking_reaches_ready_and_respects_cancellation(self):
        with self.request("/api/orders", {**self.order, "payment": "qr"}) as response:
            json.load(response)
        with database(self.db_path) as db:
            row = db.execute("SELECT * FROM orders").fetchone()
            receipt = row["receipt_token"]
            ready = int(datetime.fromisoformat(row["pickup_at"]).timestamp())
            order_tracking.start_demo(db, row, 25, ready - 1500)
            for elapsed, expected in [(10, "new"), (100, "accepted"), (1500, "ready")]:
                order_tracking.advance(db, ready - 1500 + elapsed, receipt)
                self.assertEqual(db.execute("SELECT status FROM orders").fetchone()[0], expected)
            db.execute("UPDATE orders SET status = 'cancelled'")
            order_tracking.advance(db, ready + 100, receipt)
        with self.request("/api/order-status?receipt=" + receipt) as response:
            result = json.load(response)
        self.assertEqual(result["status"], "cancelled")
        self.assertNotIn("phone", result)
        with self.request("/api/order-status?receipt=" + "0" * 48) as missing:
            self.assertEqual(missing.code, 404)
            self.assertEqual(json.load(missing), {})

    def test_staff_can_change_removals_without_rewriting_existing_orders(self):
        dish = {"item": "salad", "name": MENU["salad"]["name"], "description": MENU["salad"]["description"],
                "price": str(MENU["salad"]["price"]), "edit_removable_ingredients": "1",
                "removable_ingredients": "Cucumber, Red onion, red onion"}
        with database(self.db_path) as db:
            catalog.update(db, dish)
            item = catalog.load(db)["salad"]
        key = next(key for key, label, _ in menu_options.removable_ingredients(item) if label == "Red onion")
        with self.request("/api/orders", {**self.order, "items": {f"salad.mixed.no-{key}": 1}}) as response:
            self.assertEqual(response.code, 201)
        with database(self.db_path) as db:
            catalog.update(db, {**dish, "removable_ingredients": ""})
            row = db.execute("SELECT items FROM orders").fetchone()
            self.assertEqual(catalog.load(db)["salad"]["ingredients"], [])
        line = kitchen_order_line(json.loads(row["items"])[0])
        self.assertIn("kitchen-removals", line)
        self.assertIn("No Red onion", line)
        with self.request("/api/orders", {**self.order, "request_id": "another-test-request-7412",
                                           "items": {f"salad.mixed.no-{key}": 1}}) as response:
            self.assertEqual(response.code, 409)
            self.assertEqual(json.load(response)["code"], "menu_options_changed")

    def test_ingredient_removals_are_kept_with_the_order(self):
        order = {**self.order, "items": {"salad.mixed.no-tomatoes.keep.no-cucumber": 1,
                                         "margherita.large.mozzarella": 1}}
        with self.request("/api/orders", order) as response:
            self.assertEqual(response.code, 201)
        with database(self.db_path) as db:
            row = db.execute("SELECT receipt_token FROM orders").fetchone()
        with self.request("/order-status?receipt=" + row["receipt_token"]) as response:
            receipt = response.read().decode()
        self.assertIn("No cherry tomatoes", receipt)
        self.assertIn("No cucumber", receipt)
        self.assertIn("Extra mozzarella", receipt)
        self.assertNotIn("No rocket", receipt)

    def test_soda_choices_appear_in_order_receipt(self):
        order = {**self.order, "items": {"cola.orange": 1, "cola.cola-zero": 1}}
        with self.request("/api/orders", order) as response:
            self.assertEqual(response.code, 201)
        with database(self.db_path) as db:
            row = db.execute("SELECT receipt_token, total FROM orders").fetchone()
            self.assertEqual(row["total"], 70000)
        with self.request("/order-status?receipt=" + row["receipt_token"]) as response:
            receipt = response.read().decode()
        self.assertIn("Soda", receipt)
        self.assertIn("Orange soda", receipt)
        self.assertIn("Cola Zero", receipt)

    def test_cancelled_qr_cannot_be_paid_later(self):
        with self.request("/api/orders", {**self.order, "payment": "qr"}) as response:
            checkout = json.load(response)["checkout"]
        for decision in ("cancel", "pay"):
            with self.request("/payment", {"order": self.order["request_id"], "decision": decision},
                              form=True) as response:
                self.assertIn("cancelled_order=", response.url)
        with self.request(checkout) as response:
            self.assertIn("cancelled_order=", response.url)
        with database(self.db_path) as db:
            self.assertEqual(tuple(db.execute("SELECT paid, status FROM orders").fetchone()), (0, "cancelled"))

    def test_phone_pays_the_qr_order_and_the_checkout_page_moves_on(self):
        with self.request("/api/orders", {**self.order, "payment": "qr"}) as response:
            checkout = json.load(response)["checkout"]
        key = self.order["request_id"]
        with self.request(checkout) as response:
            self.assertIn(f'href="/pay?order={key}"', response.read().decode())
        with self.request(f"/api/payment-status?order={key}") as response:
            self.assertEqual(json.load(response), {"state": "waiting"})
        with self.request(f"/pay?order={key}") as response:
            page = response.read().decode()
        self.assertIn("Swipe to pay", page)
        self.assertNotIn(self.order["name"], page)
        for _ in range(2):
            with self.request("/payment", {"order": key, "decision": "pay", "from": "phone"}, form=True) as response:
                self.assertIn("/pay?order=", response.url)
                self.assertIn("Payment complete", response.read().decode())
        with self.request(f"/api/payment-status?order={key}") as response:
            self.assertEqual(json.load(response), {"state": "paid"})
        with self.request(checkout) as response:
            self.assertIn("/order-status?receipt=", response.url)
        with database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT paid FROM orders").fetchone()[0], 1)

    def test_phone_cannot_pay_a_closed_or_unknown_order(self):
        with self.request("/api/orders", {**self.order, "payment": "qr"}):
            pass
        with database(self.db_path) as db:
            db.execute("UPDATE orders SET created = '2020-01-01 00:00:00'")
        key = self.order["request_id"]
        with self.request("/payment", {"order": key, "decision": "pay", "from": "phone"}, form=True) as response:
            self.assertIn("This payment is closed", response.read().decode())
        with self.request("/pay?order=unknown-order-1234") as response:
            self.assertEqual(response.code, 404)
        with database(self.db_path) as db:
            self.assertEqual(db.execute("SELECT paid FROM orders").fetchone()[0], 0)

    def test_qr_code_only_leads_to_this_site(self):
        host = self.server_url.removeprefix("http://")
        cases = {f"http://{host}": 200, f"http://{host}/~/+/l/da": 200, "https://nordic-napels.streamlit.app/~/+": 200,
                 "https://example.com": 404, f"http://{host}/s/abcdefghijklmnopqrstuvwxyz": 404}
        for site, status in cases.items():
            query = urlencode({"order": self.order["request_id"], "site": site})
            with self.subTest(site=site), self.request("/api/payment-qr?" + query) as response:
                self.assertEqual(response.code if status != 200 else response.status, status)

    def test_stripe_uses_whole_vnd_to_charge_and_reconcile(self):
        with patch("payments.stripe_request", return_value={"url": "https://checkout.stripe.com/fixture"}) as stripe:
            with self.request("/api/orders", {**self.order, "payment": "online"}) as response:
                order = json.load(response)
        fields = stripe.call_args.args[2]
        self.assertEqual(fields["line_items[0][price_data][currency]"], "vnd")
        self.assertEqual(fields["line_items[0][price_data][unit_amount]"], 209000)
        session = {"metadata": {"order_reference": order["reference"]}, "payment_status": "paid", "amount_total": 209000}
        with database(self.db_path) as db:
            self.assertIsNone(payments.record_payment(db, {**session, "currency": "dkk"}))
            self.assertEqual(db.execute("SELECT paid FROM orders").fetchone()[0], 0)
            for _ in range(2):
                self.assertEqual(payments.record_payment(db, {**session, "currency": "vnd"})["reference"],
                                 order["reference"])
            self.assertEqual(db.execute("SELECT paid FROM orders").fetchone()[0], 1)
        with patch("payments.retrieve_checkout", return_value={**session, "currency": "vnd"}):
            with self.request("/betaling?session_id=cs_fixture") as response:
                self.assertIn("/order-status?receipt=", response.url)
                self.assertIn("Paid online", response.read().decode())


if __name__ == "__main__":
    unittest.main()
