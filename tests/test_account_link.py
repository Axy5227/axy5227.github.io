"""The way in to the customer club must be easy to find: a sign-in link at the top of every customer page."""

import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen

import app
import club
import localization


class AccountLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        path = str(Path(cls.folder.name) / "test.sqlite3")
        app.initialize(path)
        cls.server = app.RestaurantServer(("127.0.0.1", 0), path, False, True, classroom_demo=True)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def page(self, path):
        with urlopen(f"http://127.0.0.1:{self.server.server_port}{path}") as response:
            return response.read().decode()

    def test_customer_pages_have_the_link_in_the_top_bar(self):
        for path in ("/", "/club", "/book", "/privacy"):
            with self.subTest(path):
                page = self.page(path)
                head = page[page.index("<header class=\"site-head\""):page.index("</header>")]
                self.assertEqual(head.count('id="account-link"'), 1)
                self.assertIn('href="/club#signin-title"', head)
                self.assertIn('src="/account.js?v=', page)

    def test_staff_pages_do_not_have_it(self):
        self.assertNotIn("account-link", self.page("/admin/login"))

    def test_the_link_is_translated(self):
        for language in ("da", "vi", "de", "fr"):
            self.assertNotIn("Sign in</span>", localization.html(club.ACCOUNT_LINK, language))
        self.assertIn("Log ind</span>", self.page("/?lang=da"))

    def test_the_script_and_the_places_it_links_to_exist(self):
        self.assertIn("club-account", self.page("/account.js"))
        page = self.page("/club")
        for place in ("signin-title", "signup-title", "account-title"):
            self.assertIn(f'id="{place}"', page)


if __name__ == "__main__":
    unittest.main()
