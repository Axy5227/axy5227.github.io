"""The wheel of prizes: its settings, its prizes and how the server picks one.

The browser only shows the turn. The prize is picked here, by weight, before the
wheel moves, and is saved as a reward on the customer's account (see club.py).
"""

import json
import secrets

import localization


DEFAULTS = {"wheel": 1, "minimum": 150_000, "maximum": 100_000, "days": 14}
# kind, value, dish and weight. The weights add up to 100, so they read as percent.
PRIZES = (("percent", 10, None, 50), ("item", 1, "cola", 15), ("percent", 15, None, 20),
          ("item", 1, "tiramisu", 10), ("percent", 20, None, 5))


def initialize(db):
    # A spin outlives its account for a while: signing up again with the same email gives the same prize.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS club_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1), wheel INTEGER NOT NULL CHECK (wheel IN (0, 1)),
            minimum INTEGER NOT NULL CHECK (minimum >= 0), maximum INTEGER NOT NULL CHECK (maximum > 0),
            days INTEGER NOT NULL CHECK (days > 0)
        );
        CREATE TABLE IF NOT EXISTS wheel_prizes (
            id INTEGER PRIMARY KEY, position INTEGER NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('percent', 'item')),
            value INTEGER NOT NULL CHECK (value > 0 AND (kind <> 'percent' OR value <= 100)),
            item_id TEXT, weight INTEGER NOT NULL CHECK (weight >= 0),
            CHECK ((kind = 'item') = (item_id IS NOT NULL))
        );
        CREATE TABLE IF NOT EXISTS wheel_spins (
            id INTEGER PRIMARY KEY, customer_id INTEGER UNIQUE REFERENCES customers(id) ON DELETE SET NULL,
            email_hash TEXT NOT NULL UNIQUE, prize_id INTEGER NOT NULL REFERENCES wheel_prizes(id),
            reward_id INTEGER REFERENCES rewards(id) ON DELETE SET NULL, created INTEGER NOT NULL
        );
    """)
    db.execute("INSERT INTO club_settings (id, wheel, minimum, maximum, days) VALUES (1, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
               tuple(DEFAULTS.values()))
    if not db.execute("SELECT 1 FROM wheel_prizes LIMIT 1").fetchone():
        db.executemany("INSERT INTO wheel_prizes (position, kind, value, item_id, weight) VALUES (?, ?, ?, ?, ?)",
                       [(position, *prize) for position, prize in enumerate(PRIZES)])


def settings(db):
    return dict(db.execute("SELECT wheel, minimum, maximum, days FROM club_settings WHERE id = 1").fetchone())


def every_prize(db):
    return [dict(row) for row in db.execute("""SELECT p.id, p.kind, p.value, p.item_id, p.weight, m.name AS item
        FROM wheel_prizes p LEFT JOIN menu_items m ON m.id = p.item_id ORDER BY p.position""")]


def with_chances(prizes):
    """Add each prize's chance in percent. A prize without weight, or whose dish is gone, has none."""
    weights = [prize["weight"] if prize["kind"] == "percent" or prize["item"] else 0 for prize in prizes]
    total = sum(weights)
    return [prize | {"chance": 100 * weight / total if total else 0} for prize, weight in zip(prizes, weights)]


def on_offer(db):
    """The prizes a guest can win now, or an empty list when the wheel is off."""
    if not settings(db)["wheel"]:
        return []
    return [prize for prize in with_chances(every_prize(db)) if prize["chance"]]


def for_browser(db, prizes, language):
    """The prizes as wheel.js draws them, with the dishes' names in the guest's language."""
    names = {row["item_id"]: row["name"] for row in db.execute("""SELECT item_id, name FROM menu_item_translations
        WHERE language = ? AND item_id IN (SELECT item_id FROM wheel_prizes)""", (language,)) if row["name"]}
    return json.dumps([{key: prize[key] for key in ("id", "kind", "value", "chance")} | {
        "item": names.get(prize["item_id"]) or localization.translate(prize["item"] or "", language)} for prize in prizes])


def pick(prizes):
    return secrets.SystemRandom().choices(prizes, [prize["weight"] for prize in prizes])[0]


def whole_number(form, name, low, high, message):
    value = form.get(name, "").strip()
    if not value.isascii() or not value.isdecimal() or len(value) > 9 or not low <= int(value) <= high:
        raise ValueError(message)
    return int(value)


def update(db, form):
    """Save the settings and weights from admin. Prizes that are already won do not change."""
    limits = (whole_number(form, "minimum", 0, 5_000_000, "Enter a minimum order from 0 to 5,000,000 VND."),
              whole_number(form, "maximum", 1000, 1_000_000, "Enter a highest discount from 1,000 to 1,000,000 VND."),
              whole_number(form, "days", 1, 90, "Enter from 1 to 90 days."))
    prizes = [prize | {"weight": whole_number(form, f"weight{prize['id']}", 0, 1000, "Enter a weight from 0 to 1,000 for every prize.")}
              for prize in every_prize(db)]
    if not any(prize["chance"] for prize in with_chances(prizes)):
        raise ValueError("At least one prize needs a weight above 0.")
    db.execute("UPDATE club_settings SET wheel = ?, minimum = ?, maximum = ?, days = ? WHERE id = 1",
               (int(form.get("wheel") == "1"), *limits))
    db.executemany("UPDATE wheel_prizes SET weight = ? WHERE id = ?", [(prize["weight"], prize["id"]) for prize in prizes])
