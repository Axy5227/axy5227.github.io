"""Editable restaurant contact and visitor information."""

from html import escape
import re
from urllib.parse import urlsplit


FIELDS = {
    "address": ("Restaurant address", 320),
    "map_url": ("Map link", 900),
    "phone": ("Phone number", 32),
    "parking": ("Parking", 500),
    "transport": ("Public transport", 500),
    "parking_da": ("Parking in Danish", 500),
    "transport_da": ("Public transport in Danish", 500),
    "parking_vi": ("Parking in Vietnamese", 500),
    "transport_vi": ("Public transport in Vietnamese", 500),
}


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS restaurant_location (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        address TEXT NOT NULL DEFAULT '', map_url TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
        parking TEXT NOT NULL DEFAULT '', transport TEXT NOT NULL DEFAULT '',
        parking_da TEXT NOT NULL DEFAULT '', transport_da TEXT NOT NULL DEFAULT '',
        parking_vi TEXT NOT NULL DEFAULT '', transport_vi TEXT NOT NULL DEFAULT ''
    )""")
    db.execute("INSERT INTO restaurant_location (id) VALUES (1) ON CONFLICT DO NOTHING")


def load(db):
    return dict(db.execute("SELECT * FROM restaurant_location WHERE id = 1").fetchone())


def dial(phone):
    digits = "".join(character for character in phone if character.isascii() and character.isdigit())
    return ("+" if phone.startswith("+") else "") + digits


def save(db, form):
    values = {key: form.get(key, "").replace("\r\n", "\n").replace("\r", "\n").strip() for key in FIELDS}
    if any(len(values[key]) > limit for key, (_, limit) in FIELDS.items()):
        raise ValueError("One of the contact fields is too long.")
    phone = values["phone"]
    if phone and (not re.fullmatch(r"\+?[0-9(). -]+", phone) or not 7 <= len(dial(phone).lstrip("+")) <= 15):
        raise ValueError("Enter a valid restaurant phone number.")
    url = values["map_url"]
    if url:
        try:
            target = urlsplit(url)
            if (target.scheme not in {"http", "https"} or not target.hostname or target.username is not None
                    or any(c.isspace() or ord(c) < 32 or c == "\\" for c in url)):
                raise ValueError
        except ValueError:
            raise ValueError("Enter a complete map link starting with https:// or http://.") from None
    assignments = ", ".join(f"{key} = ?" for key in FIELDS)
    db.execute(f"UPDATE restaurant_location SET {assignments} WHERE id = 1", tuple(values.values()))


def summary(db):
    details = load(db)
    return {key: details[key] for key in ("address", "map_url", "phone")} | {"dial": dial(details["phone"])}


def view(details, language="en", compact=False):
    address, url, phone = (details[key] for key in ("address", "map_url", "phone"))
    links = []
    if url:
        links.append(f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener">Get directions</a>')
    if phone:
        links.append(f'<a href="tel:{dial(phone)}"><span>Call</span> <span data-user-content>{escape(phone)}</span></a>')
    travel = []
    if not compact:
        for key, label in (("parking", "Parking"), ("transport", "Public transport")):
            value = details.get(f"{key}_{language}") or details[key]
            if value:
                travel.append(f'<dt>{label}</dt><dd data-user-content>{escape(value)}</dd>')
    if not (address or links or travel):
        return ""
    line = f'<address data-user-content>{escape(address)}</address>' if address else ""
    link_list = '<div class="location-links">' + "".join(links) + "</div>" if links else ""
    travel_list = '<dl class="location-travel">' + "".join(travel) + "</dl>" if travel else ""
    return f'<div class="location-info"><h3>Contact and location</h3>{line}{link_list}{travel_list}</div>'


def admin_panel(details, csrf):
    def field(key):
        label, limit = FIELDS[key]
        kind = {"map_url": "url", "phone": "tel"}.get(key)
        if kind:
            value = escape(details[key], quote=True)
            control = f'<input name="{key}" type="{kind}" maxlength="{limit}" value="{value}">'
        else:
            value = escape(details[key])
            control = f'<textarea name="{key}" rows="2" maxlength="{limit}" data-user-content>{value}</textarea>'
        return f'<label>{label}{control}</label>'

    base = "".join(field(key) for key in ("address", "map_url", "phone", "parking", "transport"))
    translations = "".join(field(key) for key in ("parking_da", "transport_da", "parking_vi", "transport_vi"))
    return f"""<section class="panel availability" id="location-admin">
      <h2>Contact and location</h2>
      <p class="field-help">Add the details guests need to find the restaurant. Empty fields are hidden from guests.</p>
      <form method="post" action="/admin/location">
        <input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">
        {base}
        <details class="menu-edit-locales"><summary>Optional translations</summary>{translations}</details>
        <button>Save contact details</button>
      </form></section>"""

