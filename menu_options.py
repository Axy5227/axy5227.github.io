"""Server-authoritative dish options, meal deals and removable ingredients.

The options live in the option_groups and option_choices tables, and the
ingredients a guest may leave out in menu_item_ingredients. A choice that is
another dish (a pizza or drink in a meal deal) points at menu_items and takes
its name from there. menu_options.json only seeds dishes that are new.
"""

from hashlib import blake2s
import json
from pathlib import Path

SEED = json.loads(Path(__file__).with_name("menu_options.json").read_text(encoding="utf-8"))
# item id -> option groups, read from the database by load(). Options are not
# edited at runtime, so the app reads them once at startup.
GROUPS = {}


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS option_groups (
            id INTEGER PRIMARY KEY, item_id TEXT NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE,
            position INTEGER NOT NULL, label TEXT NOT NULL, UNIQUE (item_id, position)
        );
        CREATE TABLE IF NOT EXISTS option_choices (
            group_id INTEGER NOT NULL REFERENCES option_groups(id) ON DELETE CASCADE,
            choice_key TEXT NOT NULL, position INTEGER NOT NULL, label TEXT,
            price INTEGER NOT NULL DEFAULT 0, component TEXT REFERENCES menu_items(id),
            parts TEXT, PRIMARY KEY (group_id, choice_key),
            CHECK ((label IS NULL) <> (component IS NULL))
        );
        CREATE TABLE IF NOT EXISTS option_choice_allergens (
            group_id INTEGER NOT NULL, choice_key TEXT NOT NULL, allergen TEXT NOT NULL,
            PRIMARY KEY (group_id, choice_key, allergen),
            FOREIGN KEY (group_id, choice_key) REFERENCES option_choices(group_id, choice_key) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS menu_item_ingredients (
            item_id TEXT NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE,
            ingredient_key TEXT NOT NULL, position INTEGER NOT NULL, label TEXT NOT NULL, omission TEXT NOT NULL,
            PRIMARY KEY (item_id, ingredient_key)
        )
    """)


def seed(db, item_ids):
    """Add the seed options and ingredients of dishes that were just added to menu_items.

    Everything goes in a few batches, so a new database fills quickly over a slow connection.
    """
    groups = [(item_id, position, group) for item_id in item_ids
              for position, group in enumerate(SEED["groups"].get(item_id, ()))]
    db.executemany("INSERT INTO option_groups (item_id, position, label) VALUES (?, ?, ?)",
                   [(item_id, position, group["label"]) for item_id, position, group in groups])
    ids = {(row["item_id"], row["position"]): row["id"] for row in db.execute("SELECT id, item_id, position FROM option_groups")}
    choices = [(ids[item_id, position], index, entry) for item_id, position, group in groups
               for index, entry in enumerate(group["choices"])]
    db.executemany("""INSERT INTO option_choices (group_id, choice_key, position, label, price, component, parts)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   [(group_id, entry["id"], index, entry.get("label"), entry.get("price", 0), entry.get("component"),
                     json.dumps(entry["parts"]) if "parts" in entry else None) for group_id, index, entry in choices])
    db.executemany("INSERT INTO option_choice_allergens (group_id, choice_key, allergen) VALUES (?, ?, ?)",
                   [(group_id, entry["id"], name) for group_id, _, entry in choices for name in entry.get("allergens", ())])
    db.executemany("""INSERT INTO menu_item_ingredients (item_id, ingredient_key, position, label, omission)
                      VALUES (?, ?, ?, ?, ?)""",
                   [(item_id, key, position, label, omission) for item_id in item_ids
                    for position, (key, label, omission) in enumerate(SEED["ingredients"].get(item_id, ()))])


def add_new_choices(db):
    """Add choices that menu_options.json has gained to option groups that already exist.

    A group is matched by dish, position and label. Existing choices keep their
    price and name; only their order follows the seed, so new choices sit in place.
    """
    groups = {(row["item_id"], row["position"], row["label"]): row["id"]
              for row in db.execute("SELECT id, item_id, position, label FROM option_groups")}
    order = {(row["group_id"], row["choice_key"]): row["position"]
             for row in db.execute("SELECT group_id, choice_key, position FROM option_choices")}
    taken = set(order)
    menu = {row["id"] for row in db.execute("SELECT id FROM menu_items")}
    new = [(group_id, index, entry) for item_id, seeded in SEED["groups"].items()
           for position, group in enumerate(seeded)
           if (group_id := groups.get((item_id, position, group["label"]))) is not None
           for index, entry in enumerate(group["choices"])
           if (group_id, entry["id"]) not in taken and entry.get("component", item_id) in menu]
    db.executemany("""INSERT INTO option_choices (group_id, choice_key, position, label, price, component, parts)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   [(group_id, entry["id"], index, entry.get("label"), entry.get("price", 0), entry.get("component"),
                     json.dumps(entry["parts"]) if "parts" in entry else None) for group_id, index, entry in new])
    db.executemany("INSERT INTO option_choice_allergens (group_id, choice_key, allergen) VALUES (?, ?, ?)",
                   [(group_id, entry["id"], name) for group_id, _, entry in new for name in entry.get("allergens", ())])
    if new:
        db.executemany("UPDATE option_choices SET position = ? WHERE group_id = ? AND choice_key = ?",
                       [(index, group_id, entry["id"]) for item_id, seeded in SEED["groups"].items()
                        for position, group in enumerate(seeded)
                        if (group_id := groups.get((item_id, position, group["label"]))) is not None
                        for index, entry in enumerate(group["choices"])
                        if order.get((group_id, entry["id"]), index) != index])


def choice(key, label, price=0, component=None, allergens=(), parts=None):
    option = {"id": key, "label": label, "price": price, "component": component, "allergens": allergens}
    if parts is not None:
        # The storefront shows these choices as check boxes: one per single
        # topping, and the combined choice when the guest ticks several.
        option["parts"] = parts
    return option


def load(db):
    """Read every dish's option groups into GROUPS."""
    allergens = {}
    for row in db.execute("SELECT group_id, choice_key, allergen FROM option_choice_allergens ORDER BY allergen"):
        allergens.setdefault((row["group_id"], row["choice_key"]), []).append(row["allergen"])
    choices = {}
    for row in db.execute("""SELECT c.*, m.name AS component_name FROM option_choices c
                             LEFT JOIN menu_items m ON m.id = c.component ORDER BY c.group_id, c.position"""):
        choices.setdefault(row["group_id"], []).append(choice(
            row["choice_key"], row["component_name"] if row["component"] else row["label"], row["price"],
            row["component"], tuple(allergens.get((row["group_id"], row["choice_key"]), ())),
            json.loads(row["parts"]) if row["parts"] is not None else None))
    GROUPS.clear()
    for row in db.execute("SELECT id, item_id, label FROM option_groups ORDER BY item_id, position"):
        GROUPS.setdefault(row["item_id"], []).append({"label": row["label"], "choices": choices.get(row["id"], [])})


def groups(dish):
    return GROUPS.get(dish, [])


def ingredient_entries(current, labels):
    """Turn the labels typed in admin into (key, label, omission), keeping known keys so carts stay valid."""
    known = {label.casefold(): (key, label, omission) for key, label, omission in current}
    entries = []
    for label in labels:
        normalized = label.casefold()
        if normalized in known:
            entries.append(known[normalized])
        else:
            key = blake2s(normalized.encode(), digest_size=8).hexdigest()
            entries.append((key, label, f"No {label}"))
    return entries


def set_ingredients(db, item_id, entries):
    db.execute("DELETE FROM menu_item_ingredients WHERE item_id = ?", (item_id,))
    db.executemany("""INSERT INTO menu_item_ingredients (item_id, ingredient_key, position, label, omission)
                      VALUES (?, ?, ?, ?, ?)""",
                   [(item_id, key, position, label, omission) for position, (key, label, omission) in enumerate(entries)])


def removable_ingredients(item):
    return item.get("ingredients", ())


def known_omissions(dish):
    """The omission texts seeded for a dish, for orders saved before removals were stored apart."""
    return {entry[2] for entry in SEED["ingredients"].get(dish, ())}


def removal_groups(item):
    return [{"label": label, "choices": [choice("keep", ""), choice("no-" + key, omission)]}
            for key, label, omission in removable_ingredients(item)]


class UnavailableRemoval(ValueError):
    pass


def resolve(menu, variant, quantity):
    dish, *selections = variant.split(".")
    source = menu.get(dish)
    if not source:
        raise ValueError("Unknown dish")
    standard = groups(dish)
    if selections and len(selections) < len(standard):
        raise ValueError("Invalid number of options")
    standard_keys = selections[:len(standard)] or [group["choices"][0]["id"] for group in standard]
    # Older carts include a positional "keep" value for every ingredient left in.
    removal_keys = [key for key in selections[len(standard):] if key != "keep"]
    allowed_removals = {f"no-{key}": omission for key, _, omission in removable_ingredients(source)}
    if not set(removal_keys) <= allowed_removals.keys() or len(set(removal_keys)) != len(removal_keys):
        raise UnavailableRemoval
    omissions = [allowed_removals[key] for key in removal_keys]
    selected = []
    for key, group in zip(standard_keys, standard):
        match = next((option for option in group["choices"] if option["id"] == key), None)
        if match is None:
            raise ValueError("Unknown dish option")
        selected.append(match)
    return {
        "id": variant, "dish_id": dish, "name": source["name"],
        "price": source["price"] + sum(option["price"] for option in selected), "quantity": quantity,
        "options": [menu[option["component"]]["name"] if option["component"] else option["label"]
                    for option in selected if option["label"]] + omissions,
        "removals": omissions,
        "components": [dish, *source.get("included", ()),
                       *(option["component"] for option in selected if option["component"])],
    }
