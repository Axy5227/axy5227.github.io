"""Supabase Auth, Storage and the menu table, with Supabase replaced by fakes."""

import base64
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import app
from app import MENU, MENU_SEED, RestaurantServer, configure_supabase, database, initialize
import catalog
import showcase
import supabase_api

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 20


class FakeSupabase(supabase_api.Supabase):
    def __init__(self, users=None):
        super().__init__("https://example.supabase.co", "public", "secret", prefix="test")
        self.users = users or {}
        self.files = {}

    def sign_in(self, email, password):
        return email if self.users.get(email) == password else None

    def upload(self, folder, name, data, mime):
        path = f"test/{folder}/{name}-{len(self.files)}.png"
        self.files[path] = data
        return path

    def download(self, path):
        return self.files.get(path)

    def remove(self, path):
        self.files.pop(path, None)


class SupabaseTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "supabase.sqlite3"
        initialize(self.path)
        self.addCleanup(setattr, supabase_api, "client", None)

    def test_menu_comes_from_the_menu_table(self):
        self.assertEqual(list(MENU), [item["id"] for item in MENU_SEED])
        self.assertEqual(MENU["margherita"], next(item for item in MENU_SEED if item["id"] == "margherita"))
        with database(self.path) as db:
            db.execute("UPDATE menu_items SET price = 1000 WHERE id = 'margherita'")
            catalog.seed_menu(db, [*MENU_SEED, {"id": "new-pizza", "category": "Pizza", "name": "New",
                                                "description": "Fresh.", "price": 5000, "allergens": ["Milk"]}])
            menu = catalog.base_menu(db)
        self.assertEqual(menu["margherita"]["price"], 1000)
        self.assertEqual(menu["new-pizza"]["allergens"], ["Milk"])
        self.assertEqual(list(menu)[-1], "new-pizza")

    def test_dish_images_go_to_storage_when_it_is_set_up(self):
        fake = supabase_api.client = FakeSupabase()
        item = MENU["margherita"]
        form = {"item": "margherita", "name": item["name"], "description": item["description"],
                "price": str(item["price"]), "allergens": "Wheat, Milk",
                "image_data": base64.b64encode(PNG).decode()}
        with database(self.path) as db:
            catalog.update(db, MENU, form)
            row = db.execute("SELECT image, image_path FROM menu_overrides WHERE item_id = 'margherita'").fetchone()
            self.assertIsNone(row["image"])
            self.assertIn(row["image_path"], fake.files)
            self.assertEqual(catalog.image(db, "margherita"), (PNG, "image/png"))
            self.assertTrue(catalog.load(db, MENU)["margherita"]["has_image"])
            catalog.update(db, MENU, {**form, "image_data": "", "reset_image": "1"})
            self.assertEqual(fake.files, {})
            self.assertIsNone(catalog.image(db, "margherita"))

    def test_images_stay_in_the_database_without_storage(self):
        with database(self.path) as db:
            showcase.update_photo(db, {"alt": "Oven", "visible": "1", "image_data": base64.b64encode(PNG).decode()})
            self.assertEqual(showcase.image(db, 1), (PNG, "image/png"))
        fake = supabase_api.client = FakeSupabase()
        with database(self.path) as db:
            self.assertEqual(app.move_images_to_storage(self.path), 1)
            row = db.execute("SELECT image, image_path FROM showcase_photos").fetchone()
            self.assertEqual(bytes(row["image"]), b"")
            self.assertEqual(fake.files[row["image_path"]], PNG)
            self.assertEqual(showcase.image(db, 1), (PNG, "image/png"))

    def login(self, server, username, password):
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request("POST", "/admin/login", urlencode({"username": username, "password": password}),
                           {"Content-Type": "application/x-www-form-urlencoded"})
        response = connection.getresponse()
        response.read()
        connection.close()
        return response.status

    def start(self, classroom_demo=False):
        server = RestaurantServer(("127.0.0.1", 0), self.path, False, classroom_demo=classroom_demo)
        self.addCleanup(server.server_close)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        return server

    def test_supabase_login_needs_an_active_staff_member(self):
        settings = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "public",
                    "NORDIC_ADMIN_EMAILS": "Owner@Example.test, not-an-email"}
        with patch("app.setting", lambda key, default="": settings.get(key, default)):
            configure_supabase(self.path, False)
        supabase_api.client = FakeSupabase({"owner@example.test": "right password", "guest@example.test": "pw"})
        app.provision_admin(self.path, "a local password 123")
        server = self.start()
        self.assertEqual(self.login(server, "guest@example.test", "pw"), 401)
        self.assertEqual(self.login(server, "owner@example.test", "wrong"), 401)
        # The old local admin password no longer opens admin once Supabase Auth is on.
        self.assertEqual(self.login(server, "admin", "a local password 123"), 401)
        self.assertEqual(self.login(server, "OWNER@example.test", "right password"), 303)
        with database(self.path) as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT email, role FROM staff")],
                             [("owner@example.test", "owner")])
            session = db.execute("SELECT email, role FROM sessions").fetchone()
            self.assertEqual(tuple(session), ("owner@example.test", "owner"))
            db.execute("UPDATE staff SET active = 0")
        self.assertEqual(self.login(server, "owner@example.test", "right password"), 401)

    def test_classroom_login_keeps_working_without_a_classroom_email(self):
        supabase_api.client = FakeSupabase()
        app.provision_admin(self.path, "", classroom_demo=True)
        server = self.start(classroom_demo=True)
        self.assertEqual(self.login(server, " testadmin ", "admin123 "), 303)

    def test_login_page_asks_for_an_email_with_supabase_auth(self):
        self.assertIn('type="email"', app.login_page(True, email_login=True))
        self.assertIn("Username or email", app.login_page(True, classroom_demo=True, email_login=True))
        self.assertNotIn("--set-admin", app.login_page(None, email_login=True))

    def test_settings_choose_the_client(self):
        settings = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "public"}
        client = supabase_api.configure(lambda key, default="": settings.get(key, default), "nordic_napels_demo")
        self.assertIs(supabase_api.auth(), client)
        self.assertIsNone(supabase_api.storage())
        self.assertIsNone(supabase_api.store_image("menu", "x", PNG, "image/png"))
        with self.assertRaises(ValueError):
            supabase_api.Supabase("http://example.supabase.co")
        self.assertIsNone(supabase_api.configure(lambda key, default="": default))


if __name__ == "__main__":
    unittest.main()
