"""Checks for the pizza groups and filter tags on the front page menu."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.request import urlopen

from app import RestaurantServer, initialize
import menu_tags


class MenuTagTests(unittest.TestCase):
    margherita = {"id": "margherita", "category": "Pizza", "description": "Tomatoes, fior di latte and basil."}

    def test_pizzas_are_grouped_by_tomato(self):
        white = {"id": "funghi", "category": "Pizza", "description": "Mushrooms and mozzarella."}
        self.assertEqual(menu_tags.labels(self.margherita, self.margherita)["base"], "rosse")
        self.assertEqual(menu_tags.labels(white, white)["base"], "bianche")
        self.assertEqual(menu_tags.labels({"id": "tiramisu", "category": "Desserts", "description": "Cocoa."}, None),
                         {"base": "", "tags": []})

    def test_diet_tags_are_dropped_when_staff_change_the_dish(self):
        self.assertEqual(menu_tags.labels(self.margherita, self.margherita)["tags"], ["vegetarian", "sourdough"])
        changed = {**self.margherita, "description": "Tomatoes, fior di latte and ham."}
        self.assertEqual(menu_tags.labels(changed, self.margherita)["tags"], ["sourdough"])

    def test_front_page_serves_its_own_images_and_fonts(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "site.sqlite3"
            initialize(path)
            with RestaurantServer(("127.0.0.1", 0), path, False, True, classroom_demo=True) as server:
                Thread(target=server.serve_forever, daemon=True).start()
                try:
                    base = f"http://127.0.0.1:{server.server_port}/"
                    page = urlopen(base + "?lang=da").read().decode()
                    self.assertNotIn("<!-- hero-directions -->", page)
                    self.assertIn("Vores dej", page)
                    for asset in ("crust.webp", "crust-mobile.webp", "dough.webp", "grain.webp",
                                  "fonts/inter-latin.woff2", "fonts/cormorant-vietnamese-italic.woff2"):
                        self.assertTrue(urlopen(base + asset).read(), asset)
                    dishes = {item["id"]: item for item in json.load(urlopen(base + "api/menu"))}
                    self.assertEqual(dishes["marinara"]["base"], "rosse")
                    self.assertEqual(dishes["garden"]["base"], "bianche")
                finally:
                    server.shutdown()


if __name__ == "__main__":
    unittest.main()
