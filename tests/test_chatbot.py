"""Checks for the storefront chatbot that do not call Google Gemini."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app


class ChatRequestTests(unittest.TestCase):
    def test_accepts_a_question_with_history(self):
        message, history, language = app.chat_request({
            "message": "  Do you have vegetarian pizza?  ",
            "history": [{"role": "user", "text": "Hi"}, {"role": "model", "text": "Hello!"}],
            "language": "vi",
        })
        self.assertEqual(message, "Do you have vegetarian pizza?")
        self.assertEqual(len(history), 2)
        self.assertEqual(language, "vi")

    def test_falls_back_to_english_for_unknown_languages(self):
        self.assertEqual(app.chat_request({"message": "Hi", "language": "xx"})[2], "en")

    def test_rejects_empty_long_or_malformed_requests(self):
        for payload in ({"message": "  "}, {"message": "x" * 1001}, [],
                        {"message": "Hi", "history": [{"role": "system", "text": "x"}]}):
            with self.subTest(payload=str(payload)[:40]), self.assertRaises(ValueError):
                app.chat_request(payload)

    def test_keeps_only_the_latest_turns(self):
        turns = [{"role": "user", "text": str(number)} for number in range(30)]
        history = app.chat_request({"message": "Hi", "history": turns})[1]
        self.assertEqual(len(history), app.CHAT_HISTORY_LIMIT)
        self.assertEqual(history[-1]["text"], "29")


class ChatReplyTests(unittest.TestCase):
    def test_explains_when_no_api_key_is_set(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}), patch.object(app, "setting", return_value=""):
            with self.assertRaisesRegex(app.ChatUnavailable, "not set up"):
                app.chatbot_reply(None, "Hi", [], "en")

    def test_instructions_name_the_language_and_facts(self):
        text = app.chatbot_instructions("MENU: Margherita", "da")
        self.assertIn("Danish", text)
        self.assertIn("language of the guest's latest message", text)
        self.assertIn("MENU: Margherita", text)

    def test_context_separates_labelled_dishes_and_hides_unapproved_allergens(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "chat.sqlite3"
            app.initialize(path)
            with app.database(path) as db:
                menu = app.catalog.load(db)
                db.execute("""INSERT INTO allergen_reviews VALUES ('beef-ragu', '', ?, ?, '2026-12-25 10:00:00')""",
                           (app.json.dumps(menu["beef-ragu"]["allergens"]), app.allergens.base_fingerprint(menu["beef-ragu"])))
                lines = {line[2:].split(":")[0]: line for line in app.chatbot_context(db).splitlines() if line.startswith("- ")}
        self.assertIn("VEGETARIAN", lines["Margherita"])
        for dish in ("Funghi", "Quattro Formaggi", "Prosciutto"):
            self.assertNotIn("VEGETARIAN", lines[dish])
        self.assertIn("Celery, Eggs, Milk, Sulphites, Wheat", lines["Tagliatelle with Beef Ragù"])
        self.assertIn("NOT CONFIRMED", lines["Funghi"])
        self.assertIn("those of each dish the guest chooses", lines["Pizza & Drink"])

    def test_instructions_limit_vegetarian_and_allergen_claims(self):
        text = app.chatbot_instructions("", "en")
        self.assertIn("Only call a dish vegetarian if it is labelled VEGETARIAN", text)
        self.assertIn("Never guess an allergen", text)

    def test_uses_the_configured_model(self):
        self.assertEqual(app.GEMINI_MODEL, "gemini-3.5-flash-lite")


if __name__ == "__main__":
    unittest.main()
