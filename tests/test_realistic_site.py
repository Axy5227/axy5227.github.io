"""The site presents itself as a restaurant, without words such as "demo"."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, build_opener

from app import RestaurantServer, initialize, provision_admin
import localization

WORDS = re.compile(r"demo|démo|simul|mô phỏng|classroom|prototype|undervisning", re.IGNORECASE)


class RealisticSiteTests(unittest.TestCase):
    def test_no_page_calls_itself_a_demo(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "site.sqlite3"
            initialize(path)
            provision_admin(path, "", classroom_demo=True)
            with RestaurantServer(("127.0.0.1", 0), path, False, True, classroom_demo=True) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    address = f"http://127.0.0.1:{server.server_port}"
                    guest, staff = build_opener(), build_opener(HTTPCookieProcessor())
                    staff.open(address + "/admin/login", urlencode({"username": "Testadmin", "password": "admin123"}).encode()).close()
                    pages = [(guest, page) for page in ("/", "/club", "/book", "/gift-cards", "/events", "/pizza-school", "/dough-kit",
                                                 "/privacy", "/admin/login")]
                    pages += [(staff, "/admin" + page) for page in (
                        "", "/club", "/newsletter", "/gift-cards", "/bookings", "/allergens", "/showcase", "/events", "/school")]
                    for language in localization.LANGUAGES:
                        for browser, page in pages:
                            with browser.open(f"{address}{page}?lang={language}") as response:
                                found = WORDS.findall(response.read().decode())
                            with self.subTest(page=page, language=language):
                                self.assertEqual(found, [])
                finally:
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
