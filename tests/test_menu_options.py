import unittest

import menu_options


class ToppingTest(unittest.TestCase):
    menu = {"margherita": {"id": "margherita", "name": "Margherita", "price": 139000}}

    def test_both_toppings_can_be_ordered_together(self):
        line = menu_options.resolve(self.menu, "margherita.regular.mozzarella-mushrooms", 2)
        self.assertEqual(line["price"], 139000 + 25000 + 20000)
        self.assertIn("Extra mozzarella and mushrooms", line["options"])

    def test_every_topping_combination_has_one_choice(self):
        toppings = menu_options.groups("margherita")[1]["choices"]
        combinations = [tuple(sorted(choice["parts"])) for choice in toppings]
        self.assertEqual(len(combinations), len(set(combinations)))
        singles = sum(len(choice["parts"]) == 1 for choice in toppings)
        self.assertEqual(len(combinations), 2 ** singles)
        for choice in toppings:
            parts = set(choice["parts"])
            expected = sum(option["price"] for option in toppings if len(option["parts"]) == 1 and option["parts"][0] in parts)
            self.assertEqual(choice["price"], expected)


if __name__ == "__main__":
    unittest.main()
