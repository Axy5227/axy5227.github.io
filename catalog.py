"""Menu overrides and images stored alongside the restaurant's orders."""

import base64
import binascii
import json


MAX_IMAGE_BYTES = 2 * 1024 * 1024


def load(db, defaults):
    overrides = {row["item_id"]: row for row in db.execute(
        "SELECT item_id, fields, image IS NOT NULL AS has_image FROM menu_overrides"
    )}
    menu = {}
    for key, item in defaults.items():
        row = overrides.get(key)
        menu[key] = (item | json.loads(row["fields"]) | {"has_image": bool(row["has_image"])}) if row else item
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


def update(db, defaults, form):
    key = form.get("item", "")
    if key not in defaults:
        raise ValueError("Unknown menu item.")
    fields = {}
    for field, limit in (("name", 80), ("description", 350)):
        value = form.get(field, "").strip()
        if not 1 <= len(value) <= limit:
            raise ValueError("Enter a valid dish name and description.")
        fields[field] = value
    fields["translations"] = {
        language: {field: form.get(f"{field}_{language}", "").strip()[:limit]
                   for field, limit in (("name", 80), ("description", 350))}
        for language in ("da", "vi")
    }
    price = form.get("price", "").strip()
    if not price.isascii() or not price.isdecimal() or len(price) > 8:
        raise ValueError("Enter a whole VND price from 0 to 99,999,999.")
    fields["price"] = int(price)
    fields["allergens"] = parse_allergens(form.get("allergens", ""))
    previous = load(db, defaults)[key]
    if (any(fields[k] != previous[k] for k in ("name", "description"))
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
    db.execute("""INSERT INTO menu_overrides VALUES (?, ?, ?, ?)
                  ON CONFLICT(item_id) DO UPDATE SET fields = excluded.fields,
                      image = excluded.image, image_type = excluded.image_type""",
               (key, json.dumps(fields, ensure_ascii=False), image, mime))
