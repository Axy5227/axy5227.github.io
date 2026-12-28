import sys
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[1]))

from storage import row_factory


class PostgresRowTests(unittest.TestCase):
    def test_sums_are_whole_numbers(self):
        cursor = SimpleNamespace(description=[SimpleNamespace(name="taken"), SimpleNamespace(name="name")])
        row = row_factory(cursor)((Decimal("4"), "Monday"))
        self.assertIs(type(row["taken"]), int)
        self.assertEqual(list(range(row["taken"])), [0, 1, 2, 3])
        self.assertEqual(row["name"], "Monday")


if __name__ == "__main__":
    unittest.main()
