"""Checks for the company details at the bottom of every page."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

from app import RestaurantServer, database, initialize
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

    def test_saved_contact_and_social_links_replace_the_demo_details(self):
        with database(self.path) as db:
            demo = footer.view(footer.load(db))
            self.assertIn(footer.DEMO_ADDRESS, demo)
            self.assertIn("Instagram (demo)", demo)
            location.save(db, {"address": "Main <street> 1", "phone": "+45 11 22 33 44"})
            showcase.update_social(db, {"instagram": "https://www.instagram.com/example/"})
            saved = footer.view(footer.load(db))
        self.assertIn("Main &lt;street&gt; 1", saved)
        self.assertIn('href="tel:+4511223344"', saved)
        self.assertIn('href="https://www.instagram.com/example/"', saved)
        self.assertNotIn("Instagram (demo)", saved)
        self.assertNotIn(footer.DEMO_ADDRESS, saved)


if __name__ == "__main__":
    unittest.main()
