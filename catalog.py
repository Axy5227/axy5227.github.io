"""Menu overrides and images stored alongside the restaurant's orders."""

import base64
import binascii
import json
import re
import unicodedata


MAX_IMAGE_BYTES = 2 * 1024 * 1024


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS menu_categories
                  (name TEXT PRIMARY KEY, normalized TEXT NOT NULL UNIQUE)""")
    if "is_custom" not in {row["name"] for row in db.execute("PRAGMA table_info(menu_overrides)")}:
        db.execute("ALTER TABLE menu_overrides ADD COLUMN is_custom INTEGER NOT NULL DEFAULT 0")


def categories(db, defaults):
    built_ins = dict.fromkeys(item["category"] for item in defaults.values())
    return [*built_ins, *(row["name"] for row in db.execute("SELECT name FROM menu_categories ORDER BY rowid"))]


def normalized_category(value):
    return unicodedata.normalize("NFKC", value).casefold()


def add_category(db, defaults, value):
    name = " ".join(value.split())
    if not 1 <= len(name) <= 50 or any(unicodedata.category(char) == "Cc" for char in name):
        raise ValueError("Enter a category name with up to 50 characters.")
    normalized = normalized_category(name)
    if any(normalized_category(entry) == normalized for entry in categories(db, defaults)):
        raise ValueError("A category with this name already exists.")
    db.execute("INSERT INTO menu_categories VALUES (?, ?)", (name, normalized))
    return name


def load(db, defaults):
    overrides = {row["item_id"]: row for row in db.execute(
        "SELECT item_id, fields, is_custom, image IS NOT NULL AS has_image FROM menu_overrides ORDER BY rowid"
    )}
    menu = {}
    for key, item in defaults.items():
        row = overrides.get(key)
        menu[key] = (item | json.loads(row["fields"]) | {"has_image": bool(row["has_image"])}) if row else item
    for key, row in overrides.items():
        if row["is_custom"] and key not in menu:
            menu[key] = json.loads(row["fields"]) | {"id": key, "has_image": bool(row["has_image"])}
    return menu


def image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        return "image/png"
    if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and data[12:16] in (b"VP8 ", b"VP8L", b"VP8X"):
        return "image/webp"
    return None


def decode_image(value):
    try:
        image = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Upload a JPEG, PNG or WebP image up to 2 MB.") from None
    mime = image_type(image)
    if len(image) > MAX_IMAGE_BYTES or not mime:
        raise ValueError("Upload a JPEG, PNG or WebP image up to 2 MB.")
    return image, mime


def parse_allergens(value):
    names = list(dict.fromkeys(part.strip() for part in value.split(",") if part.strip()))
    if len(names) > 20 or any(len(part) > 40 for part in names):
        raise ValueError("Enter up to 20 comma-separated allergens, with 40 characters per entry.")
    return names


def set_allergens(db, key, names):
    row = db.execute("SELECT fields FROM menu_overrides WHERE item_id = ?", (key,)).fetchone()
    fields = json.loads(row["fields"]) if row else {}
    fields["allergens"] = names
    db.execute("""INSERT INTO menu_overrides (item_id, fields) VALUES (?, ?)
                  ON CONFLICT(item_id) DO UPDATE SET fields = excluded.fields""",
               (key, json.dumps(fields, ensure_ascii=False)))


def create_dish(db, defaults, form):
    request_id = form.get("create_id", "")
    if not re.fullmatch(r"[a-f0-9]{24}", request_id):
        raise ValueError("Open the add-dish form again before saving.")
    key = "dish-" + request_id
    existing = db.execute("SELECT is_custom FROM menu_overrides WHERE item_id = ?", (key,)).fetchone()
    if existing and existing["is_custom"]:
        return key
    if key in defaults or existing:
        raise ValueError("Open the add-dish form again before saving.")
    save_dish(db, defaults, form, key, None)
    return key


def update(db, defaults, form):
    key = form.get("item", "")
    previous = load(db, defaults).get(key)
    if previous is None:
        raise ValueError("Unknown menu item.")
    save_dish(db, defaults, form, key, previous)


def save_dish(db, defaults, form, key, previous):
    fields = {}
    category = form.get("category", previous["category"] if previous else "")
    if category not in categories(db, defaults):
        raise ValueError("Choose a category from the menu.")
    fields["category"] = category
    for field, limit in (("name", 80), ("description", 350)):
        value = form.get(field, "").strip()
        if not 1 <= len(value) <= limit:
            raise ValueError("Enter a valid dish name and description.")
        fields[field] = value
    fields["translations"] = {
        language: {field: form.get(f"{field}_{language}", "").strip()[:limit]
                   for field, limit in (("name", 80), ("description", 350))}
        for language in ("da", "vi", "de", "fr")
    }
    price = form.get("price", "").strip()
    if not price.isascii() or not price.isdecimal() or len(price) > 8:
        raise ValueError("Enter a whole VND price from 0 to 99,999,999.")
    fields["price"] = int(price)
    fields["allergens"] = parse_allergens(form.get("allergens", ""))
    if form.get("edit_removable_ingredients") == "1":
        names = {}
        for part in form.get("removable_ingredients", "").split(","):
            name = part.strip()
            if name:
                names.setdefault(name.casefold(), name)
        if len(names) > 8 or any(len(name) > 40 for name in names.values()):
            raise ValueError("Enter up to eight ingredients, with 40 characters per ingredient.")
        fields["removable_ingredients"] = list(names.values())
    elif previous and "removable_ingredients" in previous:
        fields["removable_ingredients"] = previous["removable_ingredients"]
    if previous and (any(fields[k] != previous[k] for k in ("name", "description"))
                     or set(fields["allergens"]) != set(previous.get("allergens", ()))):
        db.execute("DELETE FROM allergen_reviews WHERE item_id = ? AND option_key = ''", (key,))
    data = form.get("image_data", "")
    if data:
        image, mime = decode_image(data)
    elif form.get("reset_image") == "1":
        image, mime = None, None
    else:
        old = db.execute("SELECT image, image_type FROM menu_overrides WHERE item_id = ?", (key,)).fetchone()
        image, mime = old if old else (None, None)
    db.execute("""INSERT INTO menu_overrides (item_id, fields, image, image_type, is_custom) VALUES (?, ?, ?, ?, ?)
                  ON CONFLICT(item_id) DO UPDATE SET fields = excluded.fields,
                      image = excluded.image, image_type = excluded.image_type""",
               (key, json.dumps(fields, ensure_ascii=False), image, mime, previous is None))
