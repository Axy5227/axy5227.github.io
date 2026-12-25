"""Checks for the company details at the bottom of every page."""

from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

from app import ADMIN_FORM_PAGES, RestaurantServer, database, initialize
import footer
import location
import showcase


class FooterTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "site.sqlite3"
        initialize(self.path)

    def test_every_page_has_one_translated_footer(self):
        with RestaurantServer(("127.0.0.1", 0), self.path, False, True, classroom_demo=True) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for path in ("/?lang=da", "/book?lang=da", "/admin/login?lang=da", "/missing?lang=da"):
                    try:
                        page = urlopen(f"http://127.0.0.1:{server.server_port}{path}").read().decode()
                    except HTTPError as error:
                        with error:
                            page = error.read().decode()
                    with self.subTest(path=path):
                        self.assertEqual(page.count('class="site-foot"'), 1)
                        self.assertIn("CVR-nr.", page)
                        self.assertIn("Hurtige links", page)
            finally:
                server.shutdown()
                thread.join()

    def test_a_form_address_leads_back_to_the_admin_page_with_the_form(self):
        with RestaurantServer(("127.0.0.1", 0), self.path, False, True, classroom_demo=True) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            connection = HTTPConnection("127.0.0.1", server.server_port)
            try:
                for path, page in ADMIN_FORM_PAGES.items():
                    connection.request("GET", path + "?lang=da")
                    response = connection.getresponse()
                    response.read()
                    with self.subTest(path=path):
                        self.assertEqual((response.status, response.headers["Location"]), (303, page + "?lang=da"))
            finally:
                connection.close()
                server.shutdown()
                thread.join()

    def test_saved_contact_and_social_links_replace_the_defaults(self):
        with database(self.path) as db:
            default = footer.view(footer.load(db))
            self.assertIn(footer.DEFAULT_ADDRESS, default)
            self.assertIn('role="img" aria-label="Instagram"', default)
            self.assertNotIn("YouTube", default)
            location.save(db, {"address": "Main <street> 1", "phone": "+45 11 22 33 44"})
            showcase.update_social(db, {"instagram": "https://www.instagram.com/example/"})
            saved = footer.view(footer.load(db))
        self.assertIn("Main &lt;street&gt; 1", saved)
        self.assertIn('href="tel:+4511223344"', saved)
        # The site runs inside a frame, where other sites refuse to open, so they get a new tab.
        self.assertIn('href="https://www.instagram.com/example/" target="_blank" rel="noopener"', saved)
        self.assertNotIn('role="img" aria-label="Instagram"', saved)
        self.assertNotIn(footer.DEFAULT_ADDRESS, saved)


if __name__ == "__main__":
    unittest.main()
