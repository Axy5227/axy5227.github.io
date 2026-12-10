"""Kitchen approval and dependency regression checks."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import allergens
from app import MENU, database, initialize
import catalog
import menu_options


class AllergenTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "allergens.sqlite3"
        initialize(self.path)

    def review(self, db, key, names, slot="", action="approve", checked="1"):
        menu, records = catalog.load(db, MENU), allergens.load(db)
        if slot:
            index = int(slot.split(":")[0])
            group = menu_options.groups(key)[index]
            option = next(item for item in group["choices"] if allergens.option_key(index, item) == slot)
            previous, verified = allergens.custom_option(key, index, group, option, records)
            digest = allergens.option_fingerprint(group, option, previous)
        else:
            _, verified = allergens.own_recipe(menu[key], records)
            digest = allergens.base_fingerprint(menu[key])
        allergens.save(db, MENU, dict(item=key, option=slot, allergens=names, action=action,
                                      reviewed=checked, revision=allergens.revision(digest, verified)))

    def test_recipe_edit_revokes_approval_and_hides_draft_labels(self):
        with database(self.path) as db:
            self.assertEqual(allergens.own_recipe(MENU["garden"], allergens.load(db)), (set(), False))
            with self.assertRaisesRegex(ValueError, "Confirm"):
                self.review(db, "garden", "Wheat, Milk", checked="")
            self.review(db, "garden", "Wheat, Milk")
            menu = catalog.load(db, MENU)
            self.assertEqual(allergens.own_recipe(menu["garden"], allergens.load(db)), ({"Wheat", "Milk"}, True))
            catalog.update(db, MENU, {"item": "garden", "name": menu["garden"]["name"], "description": "Changed recipe.",
                                      "price": "179000", "allergens": "Wheat, Milk, Eggs"})
            menu = catalog.load(db, MENU)
            self.assertEqual(allergens.own_recipe(menu["garden"], allergens.load(db)), (set(), False))

    def test_combo_uses_approved_fixed_parts_and_default_component_options(self):
        with database(self.path) as db:
            self.review(db, "family-pizza-box", "")
            self.review(db, "focaccia", "Wheat")
            self.review(db, "margherita", "Milk")
            self.review(db, "margherita", "Wheat", slot="0:regular")
            self.review(db, "margherita", "", slot="1:none")
            menu, records = catalog.load(db, MENU), allergens.load(db)
            self.assertEqual(allergens.base_status(menu["family-pizza-box"], menu, records), ({"Wheat"}, False))
            self.review(db, "focaccia", "", slot="0:none")
            menu, records = catalog.load(db, MENU), allergens.load(db)
            self.assertEqual(allergens.base_status(menu["family-pizza-box"], menu, records), ({"Wheat"}, True))
            group = menu_options.groups("family-pizza-box")[0]
            self.assertEqual(allergens.choice_status("family-pizza-box", 0, group, group["choices"][0], menu, records),
                             ({"Wheat", "Milk"}, True))
            self.review(db, "margherita", "Wheat", slot="0:regular", action="draft")
            self.assertEqual(allergens.choice_status("family-pizza-box", 0, group, group["choices"][0], menu, allergens.load(db)),
                             ({"Milk"}, False))

    def test_stale_approval_is_rejected(self):
        with database(self.path) as db:
            version = allergens.revision(allergens.base_fingerprint(MENU["panna"]), False)
            self.review(db, "panna", "Milk, Eggs")
            with self.assertRaisesRegex(ValueError, "changed"):
                allergens.save(db, MENU, dict(item="panna", allergens="Milk", action="approve",
                                              reviewed="1", revision=version))


if __name__ == "__main__":
    unittest.main()

