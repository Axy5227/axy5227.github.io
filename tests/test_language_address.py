"""The chosen language must survive Streamlit Cloud's proxy, which drops the language cookie."""

import unittest

try:
    import main
except ImportError:
    main = None


@unittest.skipIf(main is None, "Streamlit is not installed")
class LanguageAddressTests(unittest.TestCase):
    def test_the_address_carries_the_language_and_the_admin_session(self):
        self.assertEqual(main.site_prefix("/~/+", "", "da"), "/~/+/l/da")
        self.assertEqual(main.site_prefix("/~/+", "token", "da"), "/~/+/l/da/s/token")
        self.assertEqual(main.site_prefix("", "", "en"), "")
        self.assertEqual(main.site_prefix("", "", "../x"), "")

    def test_links_on_the_page_keep_the_language(self):
        page = main.prefixed_html('<html lang="da"><a href="/book"></a><a href="/">', "/l/da")
        self.assertIn('href="/l/da/book"', page)
        self.assertIn('href="/l/da/site"', page)
        self.assertIn('data-site-prefix="/l/da"', page)

    def test_the_language_in_the_address_replaces_an_older_cookie(self):
        self.assertEqual(main.with_cookie("a=1; restaurant_language=vi", "restaurant_language", "da"),
                         "a=1; restaurant_language=da")


if __name__ == "__main__":
    unittest.main()
