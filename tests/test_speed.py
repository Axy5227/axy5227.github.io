"""The front page and the menu are kept in memory, and files in the browser, without ever being out of date."""

from http.client import HTTPConnection
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import app
import localization
from app import ASSET_VERSIONS, RestaurantServer, database, initialize


class SpeedTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "site.sqlite3"
        initialize(self.path)
        self.server = RestaurantServer(("127.0.0.1", 0), self.path, False, True)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        connection = HTTPConnection("127.0.0.1", self.server.server_port)
        self.addCleanup(connection.close)
        connection.request("GET", path)
        response = connection.getresponse()
        return response, response.read()

    def available(self):
        return {item["id"]: item["available"] for item in json.loads(self.get("/api/menu")[1])}["diavola"]

    def test_a_second_visit_needs_no_queries(self):
        for path in ("/", "/api/menu"):
            first = self.get(path)[1]
            with patch.object(app, "database", side_effect=AssertionError("The page asked the database again.")):
                self.assertEqual(self.get(path)[1], first)

    def test_languages_are_kept_apart(self):
        self.assertIn('<html lang="en"', self.get("/")[1].decode())
        self.assertIn('<html lang="da"', self.get("/?lang=da")[1].decode())
        self.assertNotEqual(self.get("/api/menu")[1], self.get("/api/menu?lang=da")[1])

    def test_a_saved_form_shows_at_once(self):
        self.assertTrue(self.available())
        with database(self.path) as db:
            db.execute("INSERT INTO sold_out VALUES ('diavola')")
        self.assertTrue(self.available())
        connection = HTTPConnection("127.0.0.1", self.server.server_port)
        self.addCleanup(connection.close)
        # Any answer to an admin form empties the memory, also this one without a session.
        connection.request("POST", "/admin/menu", "item=diavola", {"Content-Type": "application/x-www-form-urlencoded"})
        connection.getresponse().read()
        self.assertFalse(self.available())

    def test_a_page_built_during_a_save_is_not_kept(self):
        def build():
            self.server.forget_pages()
            return "old"
        self.assertEqual(self.server.page("key", build), "old")
        self.assertEqual(self.server.page("key", lambda: "new"), "new")

    def test_files_are_kept_by_the_browser_until_they_change(self):
        page = self.get("/")[1].decode()
        for path in ("/style.css", "/app.js"):
            address = f"{path}?v={ASSET_VERSIONS[path]}"
            self.assertIn(f'"{address}"', page)
            self.assertIn("immutable", self.get(address)[0].headers["Cache-Control"])
            for other in (path, path + "?v=old"):
                self.assertEqual(self.get(other)[0].headers["Cache-Control"], "no-store")
        style = self.get("/style.css")[1].decode()
        for name in re.findall(r'url\("([^"]+)"\)', style):
            self.assertRegex(name, r"\?v=[0-9a-f]{12}$")
            self.assertEqual(self.get("/" + name)[0].status, 200)

    def test_pages_carry_only_the_strings_their_scripts_use(self):
        page = self.get("/?lang=da")[1].decode()
        words = json.loads(re.search(r'id="locale-data">(.*?)</script>', page, re.S)[1])
        self.assertLess(len(words), len(localization.STRINGS["da"]) / 2)
        for english in ("Choose options for {item}", "Add {item}", "Monday", "Card on delivery", "Unsubscribe",
                        "Enter a valid phone number."):
            self.assertIn(english, words)
        # A text put together in a script would be missing here.
        for script in Path(".").glob("*.js"):
            self.assertNotRegex(script.read_text(encoding="utf-8"), r'\bt\([^()]*" ?\+|\bt\(`', script.name)


if __name__ == "__main__":
    unittest.main()
