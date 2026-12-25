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
        menu, records = catalog.load(db), allergens.load(db)
        if slot:
            index = int(slot.split(":")[0])
            group = menu_options.groups(key)[index]
            option = next(item for item in group["choices"] if allergens.option_key(index, item) == slot)
            previous, verified = allergens.custom_option(key, index, group, option, records)
            digest = allergens.option_fingerprint(group, option, previous)
        else:
            _, verified = allergens.own_recipe(menu[key], records)
            digest = allergens.base_fingerprint(menu[key])
        allergens.save(db, dict(item=key, option=slot, allergens=names, action=action,
                                      reviewed=checked, revision=allergens.revision(digest, verified)))

    def test_recipe_edit_revokes_approval_and_hides_draft_labels(self):
        with database(self.path) as db:
            self.assertEqual(allergens.own_recipe(MENU["garden"], allergens.load(db)), (set(), False))
            with self.assertRaisesRegex(ValueError, "Confirm"):
                self.review(db, "garden", "Wheat, Milk", checked="")
            self.review(db, "garden", "Wheat, Milk")
            menu = catalog.load(db)
            self.assertEqual(allergens.own_recipe(menu["garden"], allergens.load(db)), ({"Wheat", "Milk"}, True))
            catalog.update(db, {"item": "garden", "name": menu["garden"]["name"], "description": "Changed recipe.",
                                      "price": "179000", "allergens": "Wheat, Milk, Eggs"})
            menu = catalog.load(db)
            self.assertEqual(allergens.own_recipe(menu["garden"], allergens.load(db)), (set(), False))

    def test_combo_uses_approved_fixed_parts_and_default_component_options(self):
        with database(self.path) as db:
            self.review(db, "family-pizza-box", "")
            self.review(db, "focaccia", "Wheat")
            self.review(db, "margherita", "Milk")
            self.review(db, "margherita", "Wheat", slot="0:regular")
            self.review(db, "margherita", "", slot="1:none")
            menu, records = catalog.load(db), allergens.load(db)
            self.assertEqual(allergens.base_status(menu["family-pizza-box"], menu, records), ({"Wheat"}, False))
            self.review(db, "focaccia", "", slot="0:none")
            menu, records = catalog.load(db), allergens.load(db)
            self.assertEqual(allergens.base_status(menu["family-pizza-box"], menu, records), ({"Wheat"}, True))
            group = menu_options.groups("family-pizza-box")[0]
            self.assertEqual(allergens.choice_status("family-pizza-box", 0, group, group["choices"][0], menu, records),
                             ({"Wheat", "Milk"}, True))
            self.review(db, "margherita", "Wheat", slot="0:regular", action="draft")
            self.assertEqual(allergens.choice_status("family-pizza-box", 0, group, group["choices"][0], menu, allergens.load(db)),
                             ({"Milk"}, False))

    def test_new_allergens_reach_an_existing_menu_and_keep_its_approvals(self):
        with database(self.path) as db:
            # The menu as it was before celery, soy and sulphites.
            for key, names in (("beef-ragu", "Wheat, Milk, Eggs"), ("arancini", "Wheat, Milk, Eggs")):
                catalog.set_allergens(db, key, names.split(", "))
            self.review(db, "beef-ragu", "Wheat, Milk, Eggs")
            self.review(db, "arancini", "Wheat, Milk, Eggs", action="draft")
            self.review(db, "gelato", "", slot="0:dark-chocolate")
            self.review(db, "chocolate-brownie", "Wheat, Milk, Eggs")
            db.execute("UPDATE menu_items SET description = 'Rewritten.' WHERE id = 'chocolate-brownie'")
            db.execute("DELETE FROM schema_migrations WHERE name = '2026-12-celery-soy-sulphites'")
            allergens.add_missing(db, MENU)
            menu, records = catalog.load(db), allergens.load(db)
            self.assertEqual(allergens.own_recipe(menu["beef-ragu"], records),
                             ({"Wheat", "Milk", "Eggs", "Celery", "Sulphites"}, True))
            self.assertIn("Celery", menu["arancini"]["allergens"])
            self.assertEqual(allergens.own_recipe(menu["arancini"], records), (set(), False))
            group = menu_options.groups("gelato")[0]
            self.assertEqual(allergens.custom_option("gelato", 0, group, group["choices"][1], records), (["Soy"], True))
            self.assertNotIn("Soy", menu["chocolate-brownie"]["allergens"])
            # It runs once, so a later change by the kitchen stays.
            self.review(db, "beef-ragu", "Wheat")
            allergens.add_missing(db, MENU)
            self.assertEqual(catalog.load(db)["beef-ragu"]["allergens"], ["Wheat"])

    def test_stale_approval_is_rejected(self):
        with database(self.path) as db:
            version = allergens.revision(allergens.base_fingerprint(MENU["panna"]), False)
            self.review(db, "panna", "Milk, Eggs")
            with self.assertRaisesRegex(ValueError, "changed"):
                allergens.save(db, dict(item="panna", allergens="Milk", action="approve",
                                              reviewed="1", revision=version))


if __name__ == "__main__":
    unittest.main()

