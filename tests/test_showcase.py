"""Checks for published restaurant content and review attribution."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app import database, initialize
import showcase


class ShowcaseTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "site.sqlite3"
        initialize(self.path)

    def test_review_requires_an_https_source_and_attestation(self):
        with database(self.path) as db:
            form = {"author": "Test Guest", "quote": "An example <photo> review.", "rating": "4",
                    "visible": "1", "source_url": "https://reviews.example.test/1"}
            with self.assertRaisesRegex(ValueError, "genuine"):
                showcase.update_review(db, form)
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                showcase.update_review(db, {**form, "confirmed": "1", "source_url": "/reviews"})
            showcase.update_review(db, {**form, "confirmed": "1"})
            markup, nav = showcase.public(db)
            self.assertIn("&lt;photo&gt;", markup)
            self.assertIn("https://reviews.example.test/1", markup)
            self.assertIn("4 / 5", markup)
            self.assertIn("#guest-reviews", nav)
            showcase.update_review(db, {**form, "id": "1", "visible": ""})
            self.assertEqual(showcase.public(db), ("", ""))

    def test_social_links_can_be_removed_and_require_https(self):
        with database(self.path) as db:
            showcase.update_social(db, {"instagram": "https://www.instagram.com/example/"})
            self.assertIn("instagram", showcase.socials(db))
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                showcase.update_social(db, {"facebook": "http://example.test"})
            self.assertIn("instagram", showcase.socials(db))
            showcase.update_social(db, {})
            self.assertEqual(showcase.socials(db), {})


if __name__ == "__main__":
    unittest.main()

