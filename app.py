"""Ordering and administration for a single restaurant."""

import argparse
from collections import defaultdict, deque
from datetime import datetime, timedelta
from getpass import getpass
from hashlib import scrypt, sha256
from html import escape
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.error import URLError

import allergens
import birthday
import bookings
import catalog
import club
import club_admin
import demo_orders
import customer_memory
import booking_filters
import delivery
import events
import footer
import gifts
import payments
import qr_payment
import retention
import operations
import order_tracking
import points
import preorder
import school
import showcase
import supabase_api
from supabase_api import SupabaseError
from storage import DATABASE_UNAVAILABLE, PostgresDatabase, database
import localization
import location
import menu_options
import menu_tags
import migrations
import monthly
import newsletter
import privacy
import wheel

try:
    import streamlit as st
except ImportError:
    st = None

ROOT = Path(__file__).resolve().parent
# Photo addresses carry the file size, so a replaced photo is not taken from a day-old browser cache.
PHOTO_VERSIONS = {photo.stem: photo.stat().st_size for photo in (ROOT / "dish-photos").glob("*.webp")}
# Deals without a photo of their own show one of the dishes in them.
BORROWED_PHOTOS = {"pizza-deal": "margherita"}
# menu.json only seeds the menu tables; catalog.load() reads the menu. MENU is the
# original menu, used to tell built-in dishes and their generated photos apart.
MENU_SEED = json.loads((ROOT / "menu.json").read_text(encoding="utf-8"))
MENU = {item["id"]: item for item in MENU_SEED}
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/favicon.ico": ("favicon.ico", "image/vnd.microsoft.icon"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/account.js": ("account.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/tracking.js": ("tracking.js", "text/javascript; charset=utf-8"),
    "/admin.js": ("admin.js", "text/javascript; charset=utf-8"),
    "/booking-drag.js": ("booking-drag.js", "text/javascript; charset=utf-8"),
    "/booking-filters.js": ("booking-filters.js", "text/javascript; charset=utf-8"),
    "/image-upload.js": ("image-upload.js", "text/javascript; charset=utf-8"),
    "/pay.js": ("pay.js", "text/javascript; charset=utf-8"),
    "/form-draft.js": ("form-draft.js", "text/javascript; charset=utf-8"),
    "/wheel.js": ("wheel.js", "text/javascript; charset=utf-8"),
    "/club-popup.js": ("club-popup.js", "text/javascript; charset=utf-8"),
    "/club.js": ("club.js", "text/javascript; charset=utf-8"),
    "/chatbot.js": ("chatbot.js", "text/javascript; charset=utf-8"),
    "/hero.webp": ("hero.webp", "image/webp"),
    "/hero-mobile.webp": ("hero-mobile.webp", "image/webp"),
    "/crust.webp": ("crust.webp", "image/webp"),
    "/crust-mobile.webp": ("crust-mobile.webp", "image/webp"),
    "/team.webp": ("team.webp", "image/webp"),
    "/dough-kit.webp": ("dough-kit.webp", "image/webp"),
    "/dough-balls.webp": ("dough-balls.webp", "image/webp"),
    "/school.webp": ("school.webp", "image/webp"),
    "/grain.webp": ("grain.webp", "image/webp"),
    **{f"/fonts/{font.name}": (f"fonts/{font.name}", "font/woff2") for font in (ROOT / "fonts").glob("*.woff2")},
}
ASSET_LINK = re.compile(r"""((?:\b(?:src|href|srcset)=|\burl\()["']/?)([\w./-]+)(?=["'])""")


def versioned(text):
    """Add ?v=<checksum> to links to the app's own files, so browsers can keep them until they change."""
    def link(match):
        version = ASSET_VERSIONS.get("/" + match[2])
        return f"{match[0]}?v={version}" if version else match[0]
    return ASSET_LINK.sub(link, text)


ASSET_FILES, ASSET_VERSIONS = {}, {}
# The style sheet comes last, because its own version depends on the photos and fonts it links to.
for asset_path, (asset_name, _) in sorted(ASSETS.items(), key=lambda entry: entry[0].endswith(".css")):
    if asset_path != "/" and (ROOT / asset_name).is_file():
        ASSET_FILES[asset_path] = (ROOT / asset_name).read_bytes()
        if asset_path.endswith(".css"):
            ASSET_FILES[asset_path] = versioned(ASSET_FILES[asset_path].decode()).encode()
        ASSET_VERSIONS[asset_path] = sha256(ASSET_FILES[asset_path]).hexdigest()[:12]
# How long the front page and the menu are kept in memory. Every query is a round trip to Supabase.
PAGE_SECONDS = 60
# A saved form on these addresses can change what guests see.
PUBLIC_CHANGES = ("/admin/", "/api/orders", "/api/stripe-webhook", "/payment")

# Addresses that only receive a form, and the admin page that holds the form.
ADMIN_FORM_PAGES = {
    "/admin/logout": "/admin", "/admin/status": "/admin", "/admin/pause": "/admin",
    "/admin/menu": "/admin", "/admin/menu-edit": "/admin", "/admin/menu-create": "/admin", "/admin/menu-category": "/admin",
    "/admin/menu-monthly": "/admin", "/admin/menu-preorder": "/admin",
    "/admin/hours": "/admin", "/admin/special-hours": "/admin", "/admin/delivery": "/admin", "/admin/location": "/admin",
    "/admin/bookings/settings": "/admin/bookings", "/admin/bookings/status": "/admin/bookings",
    "/admin/bookings/move": "/admin/bookings",
    "/admin/gift-cards/redeem": "/admin/gift-cards", "/admin/gift-cards/find": "/admin/gift-cards",
    "/admin/showcase/photo": "/admin/showcase", "/admin/showcase/review": "/admin/showcase",
    "/admin/showcase/social": "/admin/showcase",
}
STATUS = {
    "new": ("New", {"accepted": "Accept order", "cancelled": "Cancel order"}),
    "accepted": ("Preparing", {"ready": "Mark ready", "cancelled": "Cancel order"}),
    "ready": ("Ready", {"completed": "Mark picked up", "cancelled": "Cancel order"}),
    "completed": ("Picked up", {}),
    "cancelled": ("Cancelled", {}),
}
DEMO_METHODS = {"demo", "qr"}
DELIVERY_STATUS = {"ready": "Out for delivery", "completed": "Delivered"}
DELIVERY_ACTIONS = {"ready": "Send out for delivery", "completed": "Mark delivered"}
SESSION_SECONDS = 8 * 3600
CLASSROOM_USERNAME = "Testadmin"
CLASSROOM_PASSWORD = "admin123"
# Staff roles for Supabase logins. Only owners exist so far; later roles can
# limit what a member of staff may change in admin.
STAFF_ROLES = {"owner": "Owner"}


def setting(key, default=""):
    if key in os.environ:
        return os.environ[key]
    if st is not None:
        try:
            return st.secrets.get(key, default)
        except FileNotFoundError:
            pass
    return default


def restaurant_database(url, classroom_demo):
    schema = "nordic_napels_demo" if classroom_demo else "nordic_napels"
    return PostgresDatabase(url, schema=schema)


def initialize(path):
    with database(path) as db:
        if db.postgres:
            db.write_lock()
        migrations.initialize(db)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS admin (
                id INTEGER PRIMARY KEY CHECK (id = 1), salt BLOB NOT NULL, digest BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS staff (
                email TEXT PRIMARY KEY, role TEXT NOT NULL DEFAULT 'owner',
                active INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS sold_out (
                item_id TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY, reference TEXT UNIQUE NOT NULL,
                request_id TEXT UNIQUE NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL,
                note TEXT NOT NULL, items TEXT NOT NULL, total INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'new', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                payment TEXT NOT NULL DEFAULT 'card', paid INTEGER NOT NULL DEFAULT 0,
                request_hash TEXT, pickup_at TEXT
            );
            CREATE TABLE IF NOT EXISTS special_hours (
                date TEXT PRIMARY KEY, opens TEXT, closes TEXT
            );
            CREATE TABLE IF NOT EXISTS shop_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1), hours TEXT NOT NULL,
                lead INTEGER NOT NULL, paused INTEGER NOT NULL DEFAULT 0
            );
        """)
        session_columns = db.columns("sessions")
        if "email" not in session_columns:
            db.execute("ALTER TABLE sessions ADD COLUMN email TEXT")
        if "role" not in session_columns:
            db.execute("ALTER TABLE sessions ADD COLUMN role TEXT NOT NULL DEFAULT 'owner'")
        columns = db.columns("orders")
        if "request_hash" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN request_hash TEXT")
        if "pickup_at" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN pickup_at TEXT")
        if "demo_prepare_at" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN demo_prepare_at INTEGER")
            db.execute("ALTER TABLE orders ADD COLUMN demo_ready_at INTEGER")
        if "receipt_token" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN receipt_token TEXT")
        missing_tokens = db.execute("SELECT id FROM orders WHERE receipt_token IS NULL").fetchall()
        db.executemany("UPDATE orders SET receipt_token = ? WHERE id = ?",
                       ((secrets.token_hex(24), row["id"]) for row in missing_tokens))
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS order_receipt_token ON orders(receipt_token)")
        settings_columns = db.columns("shop_settings")
        if "capacity" not in settings_columns:
            db.execute("ALTER TABLE shop_settings ADD COLUMN capacity INTEGER NOT NULL DEFAULT 6")
        db.execute("INSERT INTO shop_settings (id, hours, lead, paused) VALUES (1, ?, 25, 0) ON CONFLICT DO NOTHING",
                   (json.dumps(operations.DEFAULT_HOURS),))
        db.execute("CREATE INDEX IF NOT EXISTS orders_by_pickup ON orders(pickup_at)")
        bookings.initialize(db)
        catalog.initialize(db, MENU_SEED)
        monthly.initialize(db)
        preorder.initialize(db)
        location.initialize(db)
        allergens.initialize(db)
        if "gift_amount" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN gift_amount INTEGER NOT NULL DEFAULT 0")
        showcase.initialize(db)
        gifts.initialize(db)
        events.initialize(db)
        school.initialize(db)
        delivery.initialize(db)
        club.initialize(db)
        customer_memory.initialize(db)
        migrations.apply(db)
        allergens.add_missing(db, MENU)
        if db.postgres:
            protect_tables(db)


def protect_tables(db):
    """Turn on row level security for the app's tables in its schema.

    The app connects as the role that owns the tables, and owners are not bound by
    row level security, so the app works as before. Supabase's anon and
    authenticated roles (the public Data API) see no rows, because there are no
    policies for them.
    """
    rows = db.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                         WHERE n.nspname = current_schema() AND c.relkind = 'r' AND NOT c.relrowsecurity
                         AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)""").fetchall()
    for row in rows:
        name = row["relname"].replace('"', '""')
        db.execute(f'ALTER TABLE "{name}" ENABLE ROW LEVEL SECURITY')


def staff_emails(classroom_demo):
    emails = str(setting("NORDIC_ADMIN_EMAILS")).split(",")
    if classroom_demo:
        emails.append(str(setting("NORDIC_CLASSROOM_EMAIL")))
    return [email for email in dict.fromkeys(value.strip().casefold() for value in emails)
            if "@" in email and len(email) <= 254]


def configure_supabase(target, classroom_demo):
    """Set up optional Supabase Auth and Storage, and add the staff named in settings."""
    client = supabase_api.configure(setting, getattr(target, "schema", "local"))
    with database(target) as db:
        db.executemany("INSERT INTO staff (email, role) VALUES (?, 'owner') ON CONFLICT (email) DO NOTHING",
                       [(email,) for email in staff_emails(classroom_demo)])
    return client


def move_images_to_storage(target):
    """Upload images kept in the database to Supabase Storage. Returns how many moved."""
    client = supabase_api.storage()
    if not client:
        raise ValueError("Set SUPABASE_URL and SUPABASE_SECRET_KEY first.")
    moved = 0
    with database(target) as db:
        for row in db.execute("""SELECT id, image, image_type FROM menu_items
                                 WHERE image IS NOT NULL AND image_path IS NULL""").fetchall():
            path = client.upload("menu", row["id"], bytes(row["image"]), row["image_type"])
            db.execute("UPDATE menu_items SET image = NULL, image_path = ? WHERE id = ?", (path, row["id"]))
            db.commit()
            moved += 1
        for row in db.execute("""SELECT id, image, mime FROM showcase_photos
                                 WHERE image_path IS NULL AND length(image) > 0""").fetchall():
            path = client.upload("gallery", "photo", bytes(row["image"]), row["mime"])
            db.execute("UPDATE showcase_photos SET image = ?, image_path = ? WHERE id = ?", (b"", path, row["id"]))
            db.commit()
            moved += 1
    return moved


def request_hash(name, phone, note, payment, quantities, scheduled_pickup="", gift_code="", address=None,
                 reward_id=None):
    fields = [name, phone, note, payment, quantities]
    if address:
        fields.append(["delivery", address])
    if scheduled_pickup:
        fields.append(scheduled_pickup)
    if gift_code:
        fields.append(["gift", gift_code])
    if reward_id:
        fields.append(["reward", reward_id])
    data = json.dumps(fields, sort_keys=True, ensure_ascii=False)
    return sha256(data.encode()).hexdigest()


def password_digest(password, salt):
    return scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)


def set_password(path, password):
    salt = secrets.token_bytes(16)
    with database(path) as db:
        db.execute("""INSERT INTO admin VALUES (1, ?, ?)
                      ON CONFLICT (id) DO UPDATE SET salt = excluded.salt, digest = excluded.digest""",
                   (salt, password_digest(password, salt)))
        db.execute("DELETE FROM sessions")


def provision_admin(target, password, *, classroom_demo=False):
    if classroom_demo:
        password = CLASSROOM_PASSWORD
    if not password:
        return
    if not classroom_demo and (not isinstance(password, str) or not 12 <= len(password) <= 256):
        raise ValueError("NORDIC_ADMIN_PASSWORD must have 12 to 256 characters.")
    with database(target) as db:
        db.write_lock()
        existing = db.execute("SELECT salt, digest FROM admin WHERE id = 1").fetchone()
        if not existing:
            salt = secrets.token_bytes(16)
            db.execute("INSERT INTO admin VALUES (1, ?, ?)", (salt, password_digest(password, salt)))
        elif classroom_demo and not secrets.compare_digest(existing["digest"], password_digest(password, existing["salt"])):
            salt = secrets.token_bytes(16)
            db.execute("UPDATE admin SET salt = ?, digest = ? WHERE id = 1", (salt, password_digest(password, salt)))
            db.execute("DELETE FROM sessions")


def provision_test_customer(target):
    """Create the shared test customer when it is missing, such as after it was deleted."""
    with database(target) as db:
        db.write_lock()
        if not club.by_email(db, club.TEST_EMAIL):
            salt = secrets.token_bytes(16)
            club.add_test_customer(db, salt, password_digest(club.TEST_PASSWORD, salt))


def money(cents):
    return f"{cents:,}".replace(",", ".") + " VND"


def layout(title, body, *, admin_subpage=False):
    flags = "".join(f'<a href="?lang={lang}" lang="{lang}" title="{name}" aria-label="{name}"></a>'
                    for lang, name in localization.LANGUAGES.items())
    languages = f'<nav class="drawer-languages" aria-label="Language">{flags}</nav>' if title == "Admin" else ""
    if admin_subpage:
        back = ('<a class="button secondary admin-back" href="/admin">'
                '<span aria-hidden="true">←</span><span>Back to admin</span></a>')
        languages = f'<div class="admin-subpage-tools">{back}{languages}</div>'
    staff = title == "Admin"
    script = f'<script src="/{"form-draft" if staff else "account"}.js" defer></script>'
    account = "" if staff else club.ACCOUNT_LINK
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="only light">
    <title>{escape(title)} | Nordic Napels</title><link rel="icon" href="/favicon.ico"><link rel="stylesheet" href="/style.css">{script}</head>
    <body><header class="site-head"><div class="wrap mast"><a class="brand" href="/">Nordic Napels</a>
    <a href="/">Back to menu</a>{account}</div></header><main class="wrap staff">{languages}{body}</main><!-- site-footer --></body></html>'''


def admin_page(body):
    return layout("Admin", body, admin_subpage=True)


def login_page(provisioned, error="", *, classroom_demo=False, email_login=False):
    message = f'<p role="alert" class="error">{escape(error)}</p>' if error else ""
    if email_login:
        label = "Username or email" if classroom_demo else "Email"
        kind = "text" if classroom_demo else "email"
        user_field = f'<label>{label}<input name="username" type="{kind}" autocomplete="username" required maxlength="254"></label>'
    else:
        user_field = '<label>Username<input name="username" autocomplete="username" required maxlength="40"></label>'
    form = f'''<form action="/admin/login" method="post">
      {user_field}
      <label>Password<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label>
      <button>Log in</button></form>'''
    if not provisioned and not email_login:
        form = '<p>Set up the admin account from the project folder with <code>python app.py --set-admin</code>.</p>'
    login = f'<section class="panel login"><h1>Admin</h1>{message}{form}</section>'
    if classroom_demo:
        login = f"""<div class="login-layout">{login}
          <aside class="panel test-login" aria-labelledby="test-login-title">
            <h2 id="test-login-title">Test login</h2>
            <dl><div><dt>Username</dt><dd><code>{CLASSROOM_USERNAME}</code></dd></div>
            <div><dt>Password</dt><dd><code>{CLASSROOM_PASSWORD}</code></dd></div></dl>
            <p>{club.TEST_LOGIN_NOTE}</p>
          </aside></div>"""
    return layout("Admin", login)


def kitchen_order_line(item):
    options = item.get("options", [])
    removals = item.get("removals")
    if removals is None:
        # Existing orders stored ingredient removals alongside ordinary options.
        dish = item.get("dish_id", item["id"].split(".")[0])
        removals = [option for option in options if option in menu_options.known_omissions(dish)]
    details = "".join(f'<small class="order-option">{escape(option)}</small>'
                      for option in options if option not in removals)
    omissions = "".join(f'<li>{escape(option)}</li>' for option in removals)
    if omissions:
        details += f'<div class="kitchen-removals"><strong>Ingredient removals</strong><ul>{omissions}</ul></div>'
    return f'<li>{item["quantity"]} × <span>{escape(item["name"])}</span>{details}</li>'


def order_cards(orders, csrf):
    token = f'<input type="hidden" name="csrf" value="{csrf}">'
    cards = []
    for order in orders:
        label, transitions = STATUS[order["status"]]
        if order["fulfilment"] == "delivery":
            label = DELIVERY_STATUS.get(order["status"], label)
            transitions = {key: DELIVERY_ACTIONS.get(key, value) for key, value in transitions.items()}
        lines = "".join(kitchen_order_line(item) for item in json.loads(order["items"]))
        actions = "".join(f'<button class="secondary" name="status" value="{key}">{value}</button>'
                          for key, value in transitions.items()
                          if key != "cancelled" or order["payment"] != "online" or not order["paid"])
        payment = payment_label(order)
        note = f'<p class="order-note" data-user-content>{escape(order["note"])}</p>' if order["note"] else ""
        when = "Ready for the driver" if order["fulfilment"] == "delivery" else "Pickup"
        pickup = f'<p><strong><span>{when}</span> {pickup_label(order["pickup_at"])}</strong></p>' if order["pickup_at"] else ""
        gift_lines = order_gift_summary(order)
        cards.append(f'''<article class="panel order" data-ref="{order["reference"]}" data-status="{order["status"]}"><header><h3>#{order["reference"]}</h3>
          <span class="pill">{label}</span></header>
          <p><span data-user-content>{escape(order["name"])}{" · " + escape(order["phone"]) if order["phone"] else ""}</span><br>
          <small>{order["created"][:16]} UTC</small></p>{pickup}{delivery.order_lines(order)}<ul>{lines}</ul>{note}
          <p><strong>{money(order["total"])}</strong> · <span>{payment}</span></p>{order_discount(order)}{gift_lines}
          <form method="post" action="/admin/status">{token}
          <input type="hidden" name="order" value="{order["id"]}">{actions}</form></article>''')
    return "".join(cards) or "<p>There are no orders yet.</p>"


def kitchen_orders(db):
    order_tracking.advance(db)
    return db.execute("""SELECT * FROM orders WHERE payment NOT IN ('online', 'demo', 'qr') OR paid = 1
        ORDER BY status IN ('completed', 'cancelled'),
                 CASE WHEN status NOT IN ('completed', 'cancelled') THEN pickup_at IS NULL END,
                 CASE WHEN status NOT IN ('completed', 'cancelled') THEN pickup_at END, id DESC""").fetchall()


def category_options(names, selected=""):
    options = "".join(f'<option value="{escape(name, quote=True)}"{" selected" if name == selected else ""}>'
                      f'{escape(name)}</option>' for name in names)
    return '<option value="">Choose a category</option>' + options


def menu_create_forms(names, token, category, draft=None):
    draft = draft or {}
    name, description, price, request_id = (escape(draft.get(field, ""), quote=True)
                                             for field in ("name", "description", "price", "create_id"))
    category_name = escape(draft.get("category_name", ""), quote=True)
    options = category_options(names, draft.get("category", category))
    category_open = " open" if "category_name" in draft else ""
    dish_open = " open" if "name" in draft else ""
    return f"""<div class="menu-create-tools">
      <details class="menu-create-card"{category_open}><summary>Add category</summary>
        <form method="post" action="/admin/menu-category#menu-admin">{token}
          <label>Category name <input name="category_name" maxlength="50" value="{category_name}" required></label>
          <button>Add category</button>
        </form>
      </details>
      <details class="menu-create-card"{dish_open}><summary>Add dish</summary>
        <form method="post" action="/admin/menu-create#menu-admin">{token}
          <input type="hidden" name="create_id" value="{request_id or secrets.token_hex(12)}">
          <label>Dish name <input name="name" maxlength="80" value="{name}" required></label>
          <label>Category <select name="category" required>{options}</select></label>
          <label>Description <textarea name="description" rows="2" maxlength="350" required>{description}</textarea></label>
          <label>Price in VND <input name="price" type="number" min="0" max="99999999" step="1" value="{price}" required></label>
          <button>Add dish</button>
        </form>
      </details>
    </div>"""


def edit_menu(db, token, selected, selected_category="", draft=None):
    names = catalog.categories(db)
    categories = {name: [] for name in names}
    open_category = selected_category
    unavailable = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
    menu = catalog.load(db)
    for key, item in menu.items():
        category = item["category"]
        cards = categories.setdefault(category, [])
        if key == selected:
            open_category = category
        image = (f'<img src="/menu-image?id={key}" alt="" class="menu-edit-image">'
                 if item.get("has_image") else "")
        locale_fields = []
        for lang, label in (("da", "Danish"), ("vi", "Vietnamese"), ("de", "German"), ("fr", "French")):
            language = item.get("translations", {}).get(lang, {})
            name, description = (escape(language.get(field, ""), quote=True) for field in ("name", "description"))
            locale_fields.append(f"""<label>Dish name ({label}) <input name="name_{lang}" value="{name}" maxlength="80"></label>
                <label>Description ({label}) <textarea name="description_{lang}" rows="2" maxlength="350">{description}</textarea></label>""")
        alternatives = "".join(locale_fields)
        options = category_options(names, category)
        available = key not in unavailable
        state = "Available" if available else "Sold out"
        allergens = escape(", ".join(item.get("allergens", ())), quote=True)
        removable = escape(", ".join(label for _, label, _ in menu_options.removable_ingredients(item)), quote=True)
        reset = ('<label class="admin-check"><input type="checkbox" name="reset_image" value="1"> Restore the original image</label>'
                 if item.get("has_image") else "")
        cards.append(f"""<details class="menu-edit-card" data-menu-item="{key}"{" open" if selected == key else ""}>
          <summary><span>{escape(item["name"])}</span><span>{money(item["price"])} · <span>{state}</span></span></summary>
          <form class="menu-edit-form" method="post" action="/admin/menu-edit">{token}
            <input type="hidden" name="item" value="{key}">
            <input type="hidden" name="image_data">
            <label>Dish name <input name="name" value="{escape(item["name"], quote=True)}" maxlength="80" required></label>
            <label>Category <select name="category" required>{options}</select></label>
            <label>Description <textarea name="description" rows="2" maxlength="350" required>{escape(item["description"])}</textarea></label>
            <details class="menu-edit-locales"><summary>Optional translations</summary>{alternatives}</details>
            <label>Price in VND <input name="price" type="number" min="0" max="99999999" step="1" value="{item["price"]}" required></label>
            <label>Allergens (comma-separated) <input name="allergens" value="{allergens}" maxlength="820"></label>
            <a href="/admin/allergens?item={key}">Open allergen review</a>
            <input type="hidden" name="edit_removable_ingredients" value="1">
            <label>Removable ingredients <input name="removable_ingredients" value="{removable}"
              maxlength="336" aria-describedby="removable-{key}"></label>
            <p class="field-help" id="removable-{key}">Separate up to eight ingredients with commas. Leave blank to disable ingredient removals for this dish.</p>
            {image}
            <label>Replace image <input class="menu-image-input" type="file" accept="image/jpeg,image/png,image/webp"></label>
            <p class="field-help">JPEG, PNG or WebP, up to 2 MB.</p>{reset}
            <p class="error menu-edit-error" role="alert" hidden></p>
            <button>Save dish</button>
          </form>
          <form class="menu-availability-form" method="post" action="/admin/menu">{token}
            <input type="hidden" name="item" value="{key}">
            <button class="secondary" name="available" value="{0 if available else 1}">{"Mark sold out" if available else "Make available"}</button>
          </form></details>""")
    empty_category = '<p class="field-help">No dishes in this category yet.</p>'
    groups = "".join(
        f'<details class="menu-edit-category"{" open" if category == open_category else ""}>'
        f'<summary>{escape(category)}</summary><div class="menu-category-dishes">{"".join(cards) or empty_category}</div></details>'
        for category, cards in categories.items()
    )
    return menu_create_forms(names, token, selected_category, draft) + monthly.admin_form(db, token, menu) + preorder.admin_form(db, token, menu) + groups


ADMIN_ICONS = {
    "orders": '<path d="M6 3h12l1 4H5zM5 7h14v13H5z"/><path d="M9 11h6M9 15h4"/>',
    "bookings": '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>',
    "menu": '<path d="M7 3v18M4 3v5a3 3 0 0 0 6 0V3M17 3c-2 2-3 5-3 8h3v10"/>',
    "allergens": '<path d="M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z"/><path d="M9 12l2 2 4-4"/>',
    "hours": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "location": '<path d="M12 21s-6-6-6-11a6 6 0 0 1 12 0c0 5-6 11-6 11z"/><circle cx="12" cy="10" r="2"/>',
    "photos": '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 17l-5-5-8 7"/>',
    "club": '<circle cx="12" cy="12" r="8"/><path d="M12 4v16M4 12h16"/><circle cx="12" cy="12" r="2"/>',
    "school": '<path d="M12 4l10 5-10 5L2 9z"/><path d="M6 11v5c3 3 9 3 12 0v-5"/>',
    "events": '<path d="M4 20h16M6 20V10l6-6 6 6v10"/><path d="M10 20v-6h4v6"/>',
    "newsletter": '<rect x="3" y="6" width="18" height="13" rx="1"/><path d="M3 7l9 7 9-7"/>',
    "gifts": '<rect x="3" y="8" width="18" height="13" rx="1"/><path d="M3 12h18M12 8v13M12 8c-2-4-6-4-6-1s6 1 6 1 6 2 6-1-4-3-6 1"/>',
}


def admin_navigation(db, orders):
    """Group the admin pages, with live counts for today's work."""
    today = datetime.now(operations.LOCAL_ZONE).date()
    waiting = sum(order["status"] in ("new", "accepted", "ready") for order in orders)
    booked = db.execute("""SELECT COUNT(*) FROM bookings WHERE starts_at >= ? AND starts_at < ?
                           AND status IN ('confirmed', 'seated')""",
                        (today.isoformat(), (today + timedelta(days=1)).isoformat())).fetchone()[0]
    groups = (
        ("Today", (("orders", "#orders", "Orders", waiting), ("bookings", "/admin/bookings", "Table bookings", booked),
                   ("school", "/admin/school", "Pizza school", school.booked(db)),
                   ("events", "/admin/events", "Event enquiries", events.waiting(db)))),
        ("Menu", (("menu", "#menu-admin", "Menu editor", None), ("allergens", "/admin/allergens", "Allergen approvals", None))),
        ("Restaurant", (("hours", "#service", "Hours and capacity", None), ("location", "#location-admin", "Contact and location", None),
                        ("photos", "/admin/showcase", "Photos, reviews and social links", None))),
        ("Sales", (("gifts", "/admin/gift-cards", "Gift cards", None),
                   ("club", "/admin/club", "Customer club", None),
                   ("newsletter", "/admin/newsletter", "Newsletter", None))),
    )
    sections = "".join(
        f'<section class="admin-nav-group" aria-labelledby="admin-nav-{index}"><h2 id="admin-nav-{index}">{title}</h2><ul>'
        + "".join(
            f'<li><a href="{href}"><svg aria-hidden="true" viewBox="0 0 24 24">{ADMIN_ICONS[icon]}</svg>'
            f'<span>{label}</span>{"" if count is None else f"<strong class=admin-count>{count}</strong>"}</a></li>'
            for icon, href, label, count in links)
        + "</ul></section>"
        for index, (title, links) in enumerate(groups))
    return f'<nav class="admin-nav" aria-label="Admin navigation">{sections}</nav>'


def staff_page(db, csrf, error="", selected="", saved=False, *, selected_category="", menu_draft=None):
    token = f'<input type="hidden" name="csrf" value="{csrf}">'
    config = operations.settings(db)
    orders = kitchen_orders(db)
    menu = edit_menu(db, token, selected, selected_category, menu_draft)
    menu_notice = (f'<p class="error" role="alert">{escape(error)}</p>' if error and menu_draft is not None
                   else '<p class="confirmation" role="status">Changes saved.</p>' if saved and (selected or selected_category)
                   else "")
    days = []
    for index, (day, hours) in enumerate(zip(operations.DAYS, config["hours"])):
        start, end = hours or ("16:00", "21:00")
        checked = " checked" if hours else ""
        days.append(f'''<fieldset class="hours-day"><legend>{day}</legend>
          <label class="hours-open"><input type="checkbox" name="day{index}" value="1"{checked}> Open</label>
          <label>From<input type="time" name="from{index}" value="{start}"></label>
          <label>To<input type="time" name="to{index}" value="{end}"></label></fieldset>''')
    pause = "Resume orders" if config["paused"] else "Pause orders"
    queue_status = "Orders paused" if config["paused"] else "Schedule active"
    message = f'<p class="error" role="alert">{escape(error)}</p>' if error and not menu_notice else ""
    confirmation = '<p class="confirmation" role="status">Changes saved.</p>' if saved and not menu_notice else ""
    special_rows = "".join(
        f"""<li><div><strong>{date}</strong> · <span>{'–'.join(hours) if hours else 'Closed'}</span></div>
        <form action="/admin/special-hours" method="post">{token}<input type="hidden" name="date" value="{date}">
          <button class="secondary" name="remove" value="1">Remove exception</button></form></li>"""
        for date, hours in config["specials"].items()
    ) or "<li>No special dates set.</li>"
    return layout("Admin", f"""<div class="staff-heading"><h1>Admin</h1>
      <form method="post" action="/admin/logout">{token}<button class="secondary">Log out</button></form></div>
      {admin_navigation(db, orders)}{message}{confirmation}
      <section id="orders">
        <div class="staff-heading"><h2>Orders</h2><form method="post" action="/admin/pause">{token}
          <button name="paused" value="{0 if config["paused"] else 1}">{pause}</button></form></div>
        <p class="field-help"><strong>{queue_status}</strong> · <span id="queue-status" role="status">Updates automatically every 4 seconds.</span></p>
        <div class="queue-tools">
          <label>Show orders <select id="queue-filter">
            <option value="active">Active orders</option><option value="all">All orders</option>
            <option value="new">New</option><option value="accepted">Preparing</option><option value="ready">Ready</option>
            <option value="completed">Picked up</option><option value="cancelled">Cancelled</option>
          </select></label>
          <label>Search orders <input type="search" id="queue-search" placeholder="Order number, name or phone"></label>
        </div>
        <p id="queue-count" class="field-help" role="status"></p>
        <div class="order-grid" id="order-grid">{order_cards(orders, csrf)}</div>
      </section>
      <div class="admin-settings-grid">
      <section class="panel availability" id="menu-admin"><h2>Menu editor</h2>
        <p class="field-help">Changes appear on the customer menu after reload. Recipe changes require a new allergen review.</p>
        {menu_notice}<div class="menu-editor">{menu}</div>
      </section>
      <section class="panel availability service-panel" id="service">
        <h2>Hours and capacity</h2><p>Vietnam local time</p>
        <form method="post" action="/admin/hours">{token}
          <div class="service-fields">
            <label>Preparation time (minutes)<input name="lead" type="number" min="5" max="180" value="{config["lead"]}" required></label>
            <label>Orders per 15 minutes<input name="capacity" type="number" min="1" max="60" value="{config["capacity"]}" required></label>
          </div>
          <div class="hours-editor">{"".join(days)}</div><button>Save regular hours and capacity</button>
        </form>
        <h3>Special opening hours</h3>
        <p class="field-help">Use a special date to override the weekly hours. Existing orders keep their pickup time.</p>
        <form method="post" action="/admin/special-hours">{token}
          <label>Date<input name="date" type="date" required></label>
          <label class="admin-check"><input name="closed" type="checkbox" value="1"> Closed all day</label>
          <div class="service-fields">
            <label>From<input name="from" type="time" value="11:00"></label>
            <label>To<input name="to" type="time" value="22:00"></label>
          </div>
          <button>Save special date</button>
        </form>
        <ul>{special_rows}</ul>
        {delivery.admin_form(delivery.settings(db), token)}
      </section>
      </div>
      {location.admin_panel(location.load(db), csrf)}
      <script src="/admin.js" defer></script><script src="/image-upload.js" defer></script>""")


def receipt_url(token):
    return f"/order-status?receipt={token}"


def receipt_data(row, details, minutes=0):
    data = {key: row[key] for key in ("reference", "total", "pickup_at", "gift_amount", "fulfilment", "delivery_fee",
                                      "discount_amount")}
    if row["fulfilment"] == "delivery" and row["pickup_at"]:
        data["arrives_at"] = delivery.arrival(row["pickup_at"], minutes)
    return data | {"receipt_url": receipt_url(row["receipt_token"]), "location": details}


def payment_label(row):
    labels = delivery.LABELS[row["fulfilment"]] | {
        "online": "Paid online", "demo": "Paid online by card", "qr": "Paid by QR code"}
    if row["gift_amount"] and row["gift_amount"] == row["total"]:
        return "Paid with gift card"
    return labels[row["payment"]]


def order_gift_summary(row):
    credit = row["gift_amount"]
    if not credit:
        return ""
    if row["status"] == "cancelled":
        return f'<p class="field-help"><span>Gift credit returned</span> <strong>{money(credit)}</strong></p>'
    return (f'<div class="order-gift-summary"><p><span>Gift card applied</span> <strong>{money(credit)}</strong></p>'
            f'<p><span>{"Amount due on delivery" if row["fulfilment"] == "delivery" else "Amount due at pickup"}</span> '
            f'<strong>{money(row["total"] - credit)}</strong></p></div>')


def order_discount(row):
    if not row["discount_amount"]:
        return ""
    return (f'<p class="order-discount"><span>{escape(row["discount_label"])}</span> '
            f'<strong>−{money(row["discount_amount"])}</strong></p>')


def pickup_label(value):
    return datetime.fromisoformat(value).astimezone(operations.LOCAL_ZONE).strftime("%d-%m-%Y · %H:%M")


def order_receipt(row, restaurant_location, minutes=0):
    payment = payment_label(row)
    pickup = (f'<div><dt>Pickup time</dt><dd>{pickup_label(row["pickup_at"])} '
              '<small>Vietnam local time</small></dd></div>') if row["pickup_at"] else ""
    if row["fulfilment"] == "delivery":
        pickup = (f'<div><dt>Estimated delivery</dt><dd>{pickup_label(delivery.arrival(row["pickup_at"], minutes))} '
                  '<small>Vietnam local time</small></dd></div>' if row["pickup_at"] else "")
        pickup += (f'<div><dt>Delivery address</dt><dd data-user-content>{escape(row["delivery_address"])}</dd></div>'
                   f'<div><dt>Delivery fee</dt><dd>{money(row["delivery_fee"])}</dd></div>')
    items = "".join(
        f'<li><div><strong>{item["quantity"]} × <span>{escape(item["name"])}</span></strong>'
        + "".join(f'<small>{escape(option)}</small>' for option in item.get("options", ()))
        + f'</div><strong>{money(item["price"] * item["quantity"])}</strong></li>'
        for item in json.loads(row["items"])
    )
    return layout("Track your order", f"""<section class="panel login payment-panel receipt">
      <h1>Order confirmation</h1>
      {order_tracking.panel(row)}
      <dl class="order-summary">
        <div><dt>Order number</dt><dd>#{row["reference"]}</dd></div>
        {pickup}<div><dt>Payment method</dt><dd>{payment}</dd></div>
      </dl>
      <ul class="review-items">{items}</ul>{order_discount(row)}
      <div class="total"><span>Order total</span><strong>{money(row["total"])}</strong></div>
      {order_gift_summary(row)}{restaurant_location}
      <p>Save this link to check your order status later.</p>
      <div class="receipt-actions">
        <a class="button" href="{receipt_url(row["receipt_token"])}">Refresh order status</a>
        <a href="/?bestilt=1#besoeg">Contact</a><a href="/?bestilt=1">Back to menu</a>
      </div></section><script src="/tracking.js" defer></script>""")


def payment_page(order):
    """Finish a card or QR payment. No money moves, so it never asks for card details."""
    total = f'<p><span>Order total</span> <strong>{money(order["total"])}</strong></p>'
    request_id = escape(order["request_id"], quote=True)
    if order["payment"] == "qr":
        return layout("QR payment", qr_payment.checkout(request_id, total))
    return layout("Online card payment", f'''<section class="panel login payment-panel"><h1>Online card payment</h1>
      <p>Check the amount and complete your payment.</p>
      {total}
      <form method="post" action="/payment">
        <input type="hidden" name="order" value="{request_id}">
        <button name="decision" value="pay">Pay now</button>
        <button class="secondary" name="decision" value="cancel">Return to the cart</button>
      </form></section>''')


def payment_order(db, request_id):
    """The order behind a card or QR payment, with whether its time to pay has run out."""
    return db.execute("""SELECT *, created < ? AS expired
                         FROM orders WHERE request_id = ? AND payment IN ('demo', 'qr')""",
                      (operations.demo_payment_cutoff(), request_id)).fetchone()


# ---------------------------------------------------------------- Chatbot ---
# The storefront chatbot answers guests with Google Gemini. The API key is read
# from GEMINI_API_KEY (environment, .streamlit/secrets.toml or Streamlit
# Secrets) and is never sent to the browser.
GEMINI_MODEL = "gemini-3.5-flash-lite"
CHAT_MESSAGE_LIMIT = 1000
CHAT_HISTORY_LIMIT = 10
CHAT_LANGUAGES = {"en": "English", "da": "Danish", "vi": "Vietnamese", "de": "German", "fr": "French"}


class ChatUnavailable(Exception):
    """The chatbot has no API key or the model could not answer."""


def chatbot_context(db):
    """Describe the restaurant from the live database, so answers match the site."""
    menu, reviews = catalog.load(db), allergens.load(db)
    current = monthly.offer(db, menu)
    listed = monthly.listed(menu, current)
    sold_out = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
    lines = ["MENU (prices in Vietnamese dong):"]
    for category in catalog.categories(db):
        if category == monthly.CATEGORY and not current:
            continue
        lines.append(f"{category}:")
        for key, item in listed.items():
            if item["category"] != category:
                continue
            details = [money(item["price"]), item.get("description", "")]
            tags = menu_tags.labels(item, MENU.get(key))["tags"]
            details += [label for tag, label in (("vegetarian", "labelled VEGETARIAN"), ("spicy", "spicy")) if tag in tags]
            details.append(allergens.describe(item, menu, reviews))
            if category == monthly.CATEGORY:
                details.append(f"only on the menu from {current['starts']} to {current['until']}"
                               + ("" if current["active"] else ", so it CANNOT be ordered yet"))
            if not item.get("available", True) or key in sold_out:
                details.append("SOLD OUT today")
            lines.append(f"- {item['name']}: " + "; ".join(part for part in details if part))
    config = operations.settings(db)
    if current and current["next"]:
        lines.append(f"The next pizza of the month is {menu[current['next']]['name']}, from {current['next_starts']}.")
    lines.append("OPENING HOURS (Vietnam time):")
    for day, hours in zip(operations.DAYS, config["hours"]):
        lines.append(f"- {day}: " + (f"{hours[0]}-{hours[1]}" if hours else "closed"))
    for day, hours in config["specials"].items():
        lines.append(f"- Special {day}: " + (f"{hours[0]}-{hours[1]}" if hours else "closed"))
    if config["paused"]:
        lines.append("Online pickup orders are paused right now.")
    lines += [text for text in (preorder.facts(db, menu), school.facts(db), events.FACTS) if text]
    prizes = wheel.on_offer(db)
    lines.append("CUSTOMER CLUB: " + (
        "a new customer creates an account, confirms the email and spins the wheel once for a prize on the first order. Prizes: "
        + ", ".join(f"{club_admin.prize_name(prize)} ({prize['chance']:.0f}% chance)" for prize in prizes) + "."
        if prizes else f"a new account gets {club.WELCOME}% off the first order.")
        + f" {club.terms(db)} Guests sign up on the Customer club page. {club.perks()} There are no other discounts. "
                 "The newsletter is voluntary and not needed for a discount.")
    contact = location.summary(db)
    lines.append(f"ADDRESS: {contact['address'] or 'not listed'}. PHONE: {contact['phone'] or 'not listed'}.")
    return "\n".join(lines)


def chatbot_instructions(context, language):
    return f"""You are the friendly assistant on the website of Nordic Napels, a pizzeria in Vietnam
that serves Neapolitan pizza with Nordic seasonal ingredients for pickup.
Reply in the language of the guest's latest message, whatever language that is
(for example Vietnamese with all its accents, Danish, English, German, French, Chinese, Korean or Japanese).
If the message is too short to tell, reply in {CHAT_LANGUAGES.get(language, "English")}, the language of the page.
Translate dish descriptions into the guest's language, but keep dish names, prices and times as written below.
Answer in at most 4 short sentences, as plain text without Markdown.
Only help with the restaurant: the menu, prices, ingredients, allergens, opening hours, pickup orders,
table booking, the pizza school, the dough kit, events and catering, gift cards, the customer club and how to find us. Politely decline other topics.
Use only the facts below. Never invent dishes, prices, discounts or opening hours.
Guests order pickup on the front page, join the club on the "Customer club" page, book a table on the "Book a table" page and buy gift cards on the "Gift cards" page.
They book the pizza school on the "Pizza school" page, read about the dough kit on the "Dough kit" page and ask for an event offer on the "Events & catering" page.
You cannot book, order or send an enquiry for the guest: point to the page.
Only call a dish vegetarian if it is labelled VEGETARIAN below. If the guest asks about any other dish, say that it
is not labelled vegetarian. Funghi and Quattro Formaggi are not: Parmesan and Gorgonzola are traditionally made with animal rennet.
Adding Parmesan to a dish also means it is no longer vegetarian. No dish is labelled vegan, so never promise that one is.
Name allergens exactly as listed for the dish and for the choices the guest mentions. Never guess an allergen or call a dish
free from one: say that it is not on the kitchen's list, and that traces are possible.
If allergens are NOT CONFIRMED, say so and ask the guest to contact the restaurant.
For severe allergies, tell the guest to contact the restaurant before ordering.
Do not ask for card details or personal data.
The restaurant is fictional. Say so if a guest asks whether it is real, but do not bring it up yourself.

{context}"""


def chatbot_reply(db, message, history, language):
    """Return the model's answer to message, given earlier turns of the conversation."""
    key = setting("GEMINI_API_KEY")
    if not key:
        raise ChatUnavailable("The chat assistant is not set up yet.")
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        raise ChatUnavailable("The chat assistant is not set up yet.") from None
    contents = [types.Content(role=turn["role"], parts=[types.Part(text=turn["text"])]) for turn in history]
    contents.append(types.Content(role="user", parts=[types.Part(text=message)]))
    try:
        client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=30000))
        response = client.models.generate_content(
            model=str(setting("GEMINI_MODEL", GEMINI_MODEL)) or GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=chatbot_instructions(chatbot_context(db), language),
                temperature=0.4, max_output_tokens=400,
            ),
        )
        answer = (response.text or "").strip()
    except Exception as error:
        # Never show provider errors to guests: they can contain request details.
        print(f"Chatbot error: {type(error).__name__}", flush=True)
        raise ChatUnavailable("The assistant could not answer right now. Try again shortly.") from None
    if not answer:
        raise ChatUnavailable("The assistant could not answer right now. Try again shortly.")
    return answer


def chat_request(payload):
    """Check the browser's chat request and return (message, history, language)."""
    if not isinstance(payload, dict):
        raise ValueError
    message = payload.get("message")
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= CHAT_MESSAGE_LIMIT:
        raise ValueError
    history = []
    for turn in (payload.get("history") or [])[-CHAT_HISTORY_LIMIT:]:
        if (not isinstance(turn, dict) or turn.get("role") not in {"user", "model"}
                or not isinstance(turn.get("text"), str) or len(turn["text"]) > 2000):
            raise ValueError
        history.append({"role": turn["role"], "text": turn["text"]})
    language = payload.get("language")
    return message.strip(), history, language if language in CHAT_LANGUAGES else "en"


def maximum_form_size(path):
    return 9 * 1024 * 1024 if path in {"/admin/menu-edit", "/admin/showcase/photo"} else 20000


class RestaurantServer(ThreadingHTTPServer):
    # The standard queue of 5 drops connections when many guests arrive at once, and they retry a second later.
    request_queue_size = 128

    def __init__(self, address, db_path, secure_cookie, demo_payments=False, *, trusted_local_proxy=False, classroom_demo=False):
        super().__init__(address, Handler)
        self.db_path = db_path
        self.secure_cookie = secure_cookie
        self.trusted_local_proxy = trusted_local_proxy
        self.classroom_demo = classroom_demo
        self.stripe = None if classroom_demo else payments.configuration()
        self.demo_payments = demo_payments
        self.attempts = defaultdict(deque)
        self.chats = defaultdict(deque)
        self.lock = threading.Lock()
        self.next_memory_cleanup = time.monotonic() + 3600
        self.next_demo_bookings = 0.0
        self.pages = {}
        self.edition = 0
        with database(db_path) as db:
            self.refresh_footer(db)

    def page(self, key, build):
        """Return build() from memory when it is less than a minute old and nothing has been saved since."""
        with self.lock:
            edition = self.edition
            expires, content = self.pages.get(key, (0.0, None))
        if time.monotonic() < expires:
            return content
        content = build()
        with self.lock:
            # A form saved while the page was built may be missing from it.
            if edition == self.edition:
                self.pages[key] = (time.monotonic() + PAGE_SECONDS, content)
        return content

    def forget_pages(self):
        with self.lock:
            self.edition += 1
            self.pages.clear()

    def refresh_footer(self, db):
        # Kept in memory so that error pages can show it without a database query.
        self.footer_details = footer.load(db)

    def footer(self, *, storefront=False):
        return footer.view(self.footer_details, gift_cards=self.demo_payments, storefront=storefront)

    def service_actions(self):
        if time.monotonic() < self.next_memory_cleanup:
            return
        self.next_memory_cleanup = time.monotonic() + 3600
        try:
            with database(self.db_path) as db:
                customer_memory.purge(db)
                club.purge(db, inactive_accounts=self.classroom_demo)
                retention.purge(db)
        except DATABASE_UNAVAILABLE:
            self.next_memory_cleanup = time.monotonic() + 60

    def allow_chat(self, address):
        """Allow 20 chat messages per guest every 5 minutes, to protect the API quota."""
        now = time.monotonic()
        with self.lock:
            for key, sent in list(self.chats.items()):
                while sent and now - sent[0] > 300:
                    sent.popleft()
                if not sent:
                    del self.chats[key]
            sent = self.chats[address]
            if len(sent) >= 20:
                return False
            sent.append(now)
            return True

    def allow_login(self, address, limit=8):
        now = time.monotonic()
        with self.lock:
            for key, attempts in list(self.attempts.items()):
                while attempts and now - attempts[0] > 300:
                    attempts.popleft()
                if not attempts:
                    del self.attempts[key]
            attempts = self.attempts[address]
            if len(attempts) >= limit:
                return False
            attempts.append(now)
            return True


class Handler(BaseHTTPRequestHandler):
    def language(self):
        explicit = parse_qs(urlsplit(self.path).query).get("lang", [""])[0]
        if explicit in localization.LANGUAGES:
            return explicit
        try:
            stored = SimpleCookie(self.headers.get("Cookie", "")).get("restaurant_language")
            if stored and stored.value in localization.LANGUAGES:
                return stored.value
        except CookieError:
            pass
        return "en"

    def log_request(self, code="-", size="-"):
        if code not in (200, "200"):
            self.log_message("%s %s %s", self.command, urlsplit(self.path).path, code)

    def reply(self, status, content, mime="text/html; charset=utf-8", headers=None):
        if self.command == "POST" and urlsplit(self.path).path.startswith(PUBLIC_CHANGES):
            # Before the answer is sent, so the next page the browser asks for is up to date.
            self.server.forget_pages()
        if mime.startswith("text/html") and content:
            source = content.decode() if isinstance(content, bytes) else content
            source = versioned(source.replace("<!-- site-footer -->", self.server.footer()))
            content = localization.html(source, self.language())
        body = content.encode() if isinstance(content, str) else content
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        if not headers or "Cache-Control" not in headers:
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer" if urlsplit(self.path).path in {"/order-status", "/api/order-status", "/booking-confirmation", "/gift-card-confirmation", "/pizza-school-booking"} else "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        explicit = parse_qs(urlsplit(self.path).query).get("lang", [""])[0]
        if explicit in localization.LANGUAGES:
            self.send_header("Set-Cookie", f"restaurant_language={explicit}; Path=/; SameSite=Lax; Max-Age=31536000")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, data, headers=None):
        if isinstance(data, dict):
            for key in ("error", "message", "status_label"):
                if key in data:
                    data[key] = localization.translate(data[key], self.language())
        self.reply(status, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8", headers)

    def redirect(self, path, cookie=None):
        headers = {"Location": path}
        if cookie:
            headers["Set-Cookie"] = cookie
        self.reply(HTTPStatus.SEE_OTHER, "", headers=headers)

    def checkout_token(self, data=None):
        # Streamlit Cloud's proxy drops the cookie, so the page also sends the key in the body.
        sent = data.get("browser") if isinstance(data, dict) else None
        if isinstance(sent, str) and sent:
            return sent
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(customer_memory.COOKIE)
            return cookie.value if cookie else ""
        except CookieError:
            return ""

    def checkout_cookie(self, token="", lifetime=0):
        secure = "; Secure" if self.server.secure_cookie else ""
        return f"{customer_memory.COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={lifetime}{secure}"

    def cookie(self, token="", lifetime=0):
        secure = "; Secure" if self.server.secure_cookie else ""
        return f"restaurant_admin={token}; Path=/admin; HttpOnly; SameSite=Lax; Max-Age={lifetime}{secure}"

    def refresh_demo_data(self, db):
        """In the demo, keep bookings and orders as full as a busy restaurant's."""
        if not self.server.demo_payments:
            return
        with self.server.lock:
            if time.monotonic() < self.server.next_demo_bookings:
                return
            self.server.next_demo_bookings = time.monotonic() + 300
        bookings.refresh_demo(db)
        demo_orders.refresh(db)
        db.commit()

    def session(self, db):
        try:
            value = SimpleCookie(self.headers.get("Cookie", "")).get("restaurant_admin")
        except CookieError:
            return None
        if not value or len(value.value) > 128:
            return None
        return db.execute("SELECT * FROM sessions WHERE token = ? AND expires > ?",
                          (sha256(value.value.encode()).hexdigest(), int(time.time()))).fetchone()

    @staticmethod
    def menu_text(item, field, language):
        override = item.get("translations", {}).get(language, {}).get(field)
        return override or localization.translate(item[field], language)

    def pickup_availability(self, db):
        config = operations.settings(db)
        now = datetime.now(operations.LOCAL_ZONE)
        window, slots = operations.available_pickups(db, config, operations.order_window(config, now),
                                                      operations.pickup_slots(config, now))
        start = now.date().isoformat()
        end = (now.date() + timedelta(days=operations.PICKUP_DAYS)).isoformat()
        upcoming = {day: hours for day, hours in config["specials"].items() if start <= day < end}
        return dict(window, scheduled_slots=slots, special_hours=upcoming, delivery=delivery.settings(db))

    def front_page(self):
        content = (ROOT / "index.html").read_text(encoding="utf-8")
        with database(self.server.db_path) as db:
            contact = location.load(db)
            details = location.view(contact, self.language()) or footer.default_contact()
            gallery, _ = showcase.public(db)
            self.server.refresh_footer(db)
            prizes = wheel.on_offer(db)
            offer, popup = club.offer(prizes), club.popup(db, prizes, self.language())
            kit = preorder.feature(db)
        for marker, value in (("<!-- account-link -->", club.ACCOUNT_LINK),
                              ("<!-- hero-directions -->", footer.directions(contact)),
                              *zip(("<!-- club-title -->", "<!-- club-text -->", "<!-- club-button -->",
                                    "<!-- club-cart -->"), offer),
                              ("<!-- club-popup -->", popup),
                              ("<!-- dough-kit -->", kit),
                              ("<!-- restaurant-location -->", details),
                              ("<!-- restaurant-showcase -->", gallery),
                              ("<!-- site-footer -->", self.server.footer(storefront=True))):
            content = content.replace(marker, value)
        return content

    def menu_json(self):
        """The menu as the front page's script reads it, in the page's language."""
        with database(self.server.db_path) as db:
            unavailable = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
            language = self.language()
            output = []
            menu, reviews = catalog.load(db), allergens.load(db)
            category_order = {name: index for index, name in enumerate(catalog.categories(db))}
            current, ahead = monthly.offer(db, menu), preorder.offers(db)
            for key, item in sorted(monthly.listed(menu, current).items(), key=lambda pair: category_order[pair[1]["category"]]):
                groups = []
                for index, group in enumerate(menu_options.groups(key)):
                    choices = []
                    for option in group["choices"]:
                        component = menu.get(option["component"], {})
                        names, approved = allergens.choice_status(key, index, group, option, menu, reviews)
                        label = self.menu_text(component, "name", language) if component else localization.translate(option["label"], language)
                        choices.append(dict(option, label=label,
                                            allergens=[localization.translate(name, language) for name in sorted(names)],
                                            allergens_verified=approved,
                                            available=option["component"] not in unavailable))
                    groups.append(dict(label=localization.translate(group["label"], language), choices=choices))
                for group in menu_options.removal_groups(item):
                    ingredient = localization.translate(group["label"], language)
                    keep, omit = group["choices"]
                    label = localization.translate(omit["label"], language)
                    if label == omit["label"]:
                        label = localization.translate("No {ingredient}", language).format(ingredient=ingredient)
                    groups.append(dict(label=ingredient, removal=True,
                                       choices=[dict(keep, available=True, allergens_verified=True),
                                                dict(omit, label=label, available=True, allergens_verified=True)]))
                included = item.get("included", ())
                available = not unavailable.intersection((key, *included)) and all(
                    any(choice["available"] for choice in group["choices"]) for group in groups)
                special = None
                if item["category"] == monthly.CATEGORY:
                    upcoming = menu.get(current["next"])
                    special = {field: current[field] for field in ("active", "starts", "until", "next_starts")}
                    special["next"] = self.menu_text(upcoming, "name", language) if upcoming else ""
                    available = available and current["active"]
                advance = ahead.get(key)
                if advance:
                    available = available and any(advance["left"].values())
                base_allergens, approved = allergens.base_status(item, menu, reviews)
                image_url, photo = "", BORROWED_PHOTOS.get(key, key)
                if item.get("has_image"):
                    image_url = f"/menu-image?id={key}"
                elif photo in PHOTO_VERSIONS and (item.get("generated_photo") or item.get("default_photo")):
                    image_url = f"/dish-photos/{photo}.webp?v={PHOTO_VERSIONS[photo]}"
                output.append(dict(
                    item, available=available, monthly=special, preorder=advance, groups=groups, **menu_tags.labels(item, MENU.get(key)),
                    category=localization.translate(item["category"], language),
                    category_key=item["category"],
                    name=self.menu_text(item, "name", language),
                    description=self.menu_text(item, "description", language),
                    image_url=image_url,
                    allergens=[localization.translate(name, language) for name in sorted(base_allergens)],
                    allergens_verified=approved,
                    feature=localization.translate(item.get("feature", ""), language),
                    servings=localization.translate(item.get("servings", ""), language),
                ))
            return json.dumps(output, ensure_ascii=False)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            self.reply(200, self.server.page(("/", self.language()), self.front_page))
            return
        if path in ASSET_FILES:
            mime = ASSETS[path][1]
            version = parse_qs(urlsplit(self.path).query).get("v", [""])[0]
            # The address changes with the file, so a cached file is never out of date.
            keep = ("public, max-age=31536000, immutable" if version == ASSET_VERSIONS[path]
                    else "public, max-age=604800" if mime == "font/woff2" else "no-store")
            self.reply(200, ASSET_FILES[path], mime, {"Cache-Control": keep})
            return
        if path == "/api/menu":
            self.reply(200, self.server.page((path, self.language()), self.menu_json), "application/json; charset=utf-8")
            return
        if path == "/api/payment-qr" and self.server.demo_payments:
            query = parse_qs(urlsplit(self.path).query)
            image = qr_payment.image(query.get("site", [""])[0], query.get("order", [""])[0], self.headers.get("Host", ""))
            if image:
                self.reply(200, image, "image/svg+xml")
            else:
                self.json(404, {"error": "Page not found."})
            return
        if path == "/club":
            with database(self.server.db_path) as db:
                page = club.page(db, self.language(), test_login=self.server.classroom_demo)
            self.reply(200, layout("Customer club", page))
            return
        if path == "/privacy":
            self.reply(200, layout("Privacy", privacy.page(short_retention=self.server.classroom_demo)))
            return
        if path.startswith("/dish-photos/"):
            filename = path.removeprefix("/dish-photos/")
            dish = filename.removesuffix(".webp")
            if filename.endswith(".webp") and dish in PHOTO_VERSIONS:
                self.reply(200, (ROOT / "dish-photos" / filename).read_bytes(), "image/webp", {"Cache-Control": "public, max-age=86400"})
                return
            self.reply(404, "")
            return
        if path in ADMIN_FORM_PAGES:
            # A form with an error stays on the form's own address. Its language links and a
            # reload ask for that address, so they open the admin page that holds the form.
            language = parse_qs(urlsplit(self.path).query).get("lang", [""])[0]
            query = f"?lang={language}" if language in localization.LANGUAGES else ""
            self.redirect(ADMIN_FORM_PAGES[path] + query)
            return
        with database(self.server.db_path) as db:
            if path in {"/book", "/booking-confirmation", "/admin/bookings"}:
                fields = {key: values[0] for key, values in parse_qs(urlsplit(self.path).query).items()}
                if path == "/book":
                    self.reply(200, layout("Book a table", bookings.booking_view(db, fields)))
                elif path == "/booking-confirmation":
                    token = fields.get("booking", "")
                    row = db.execute("SELECT * FROM booking_details WHERE token = ?", (token,)).fetchone() if bookings.identifier(token, 48) else None
                    if row:
                        details = location.view(location.load(db), compact=True)
                        self.reply(200, layout("Booking details", bookings.confirmation_view(row, details)))
                    else:
                        self.reply(404, layout("Booking details", "<h1>Booking not found</h1>"))
                else:
                    session = self.session(db)
                    if not session:
                        self.redirect("/admin/login")
                    else:
                        self.refresh_demo_data(db)
                        self.reply(200, admin_page(bookings.management_view(db, session["csrf"], fields)))
                return
            if path == "/admin/allergens":
                session = self.session(db)
                if not session:
                    self.redirect("/admin/login")
                    return
                fields = parse_qs(urlsplit(self.path).query)
                item = fields.get("item", [""])[0]
                self.reply(200, admin_page(allergens.admin_view(
                    db, session["csrf"], item, saved=fields.get("saved") == ["1"])))
                return
            if path in {"/gift-cards", "/gift-card-confirmation", "/admin/gift-cards"}:
                query = parse_qs(urlsplit(self.path).query)
                if path == "/admin/gift-cards":
                    session = self.session(db)
                    if not session:
                        self.redirect("/admin/login")
                    else:
                        self.reply(200, admin_page(gifts.admin_view(db, session["csrf"],
                                     query.get("card", [""])[0], query.get("saved") == ["1"])))
                elif path == "/gift-cards" and self.server.demo_payments:
                    self.reply(200, layout("Buy a gift card", gifts.purchase_view(school=query.get("for") == ["school"])))
                elif path == "/gift-card-confirmation":
                    token = query.get("gift", [""])[0]
                    card = db.execute("SELECT * FROM gift_cards WHERE token = ?", (token,)).fetchone() if re.fullmatch(r"[a-f0-9]{48}", token) else None
                    if card:
                        self.reply(200, layout("Gift card ready", gifts.receipt_view(card)))
                    else:
                        self.reply(404, layout("Gift cards", "<h1>Gift card not found.</h1>"))
                else:
                    self.reply(404, layout("Gift cards", "<h1>Gift cards unavailable</h1>"))
                return
            if path in {"/events", "/event-request", "/pizza-school", "/pizza-school-booking", "/dough-kit",
                        "/admin/events", "/admin/school"}:
                self.offer_page(db, path, {key: values[0] for key, values in parse_qs(urlsplit(self.path).query).items()})
                return
            if path == "/unsubscribe":
                token = parse_qs(urlsplit(self.path).query).get("mail", [""])[0]
                known = newsletter.owner(db, token) is not None
                self.reply(200, layout("Unsubscribe", newsletter.unsubscribe_view(token, valid=known)))
                return
            if path == "/admin/newsletter":
                session = self.session(db)
                if not session:
                    self.redirect("/admin/login")
                    return
                sent = parse_qs(urlsplit(self.path).query).get("sent") == ["1"]
                self.reply(200, admin_page(newsletter.admin_view(db, session["csrf"], sent=sent)))
                return
            if path == "/admin/club":
                session = self.session(db)
                if not session:
                    self.redirect("/admin/login")
                    return
                saved = parse_qs(urlsplit(self.path).query).get("saved") == ["1"]
                self.reply(200, admin_page(club_admin.view(db, session["csrf"], saved=saved)))
                return
            if path == "/admin/showcase":
                session = self.session(db)
                if not session:
                    self.redirect("/admin/login")
                    return
                query = parse_qs(urlsplit(self.path).query)
                self.reply(200, admin_page(showcase.admin_view(db, session["csrf"], query.get("saved") == ["1"])))
                return
            if path in {"/gallery-image", "/admin/gallery-image"}:
                staff = path.startswith("/admin/")
                if staff and not self.session(db):
                    self.reply(404, "")
                    return
                raw = parse_qs(urlsplit(self.path).query).get("id", [""])[0]
                key = showcase.identifier(raw)
                found = showcase.image(db, key, staff) if key is not None else None
                if found:
                    self.reply(200, *found)
                else:
                    self.reply(404, "")
                return
            if path == "/api/order-window":
                self.json(200, self.pickup_availability(db))
                return
            if path == "/menu-image":
                key = parse_qs(urlsplit(self.path).query).get("id", [""])[0]
                found = catalog.image(db, key)
                if found:
                    self.reply(200, *found)
                else:
                    self.reply(404, "")
                return
            if path in {"/order-status", "/api/order-status"}:
                token = parse_qs(urlsplit(self.path).query).get("receipt", [""])[0]
                row = None
                if re.fullmatch(r"[a-f0-9]{48}", token):
                    order_tracking.advance(db, receipt=token)
                    db.commit()
                    row = db.execute("""SELECT * FROM orders WHERE receipt_token = ?
                        AND (payment NOT IN ('online', 'demo', 'qr') OR paid = 1)""", (token,)).fetchone()
                if path == "/api/order-status":
                    self.json(200 if row else 404, order_tracking.snapshot(row) if row else {})
                elif row:
                    self.reply(200, order_receipt(row, location.view(location.load(db), compact=True),
                                                    delivery.settings(db)["minutes"]))
                else:
                    self.reply(404, layout("Order confirmation", "<h1>Order not found</h1>"))
                return
            if path == "/admin/queue":
                session = self.session(db)
                if not session:
                    self.json(403, {"error": "Sign in to see orders."})
                    return
                orders = kitchen_orders(db)
                self.json(200, {"html": localization.html(order_cards(orders, session["csrf"]), self.language()),
                                "new": [row["reference"] for row in orders if row["status"] == "new"]})
                return
            if path == "/api/customer-memory":
                self.json(200, customer_memory.status(db, customer_memory.browser_key(self.checkout_token())))
                return
            if path == "/api/payment-options":
                self.json(200, {"online": bool(self.server.stripe), "demo": self.server.demo_payments,
                                "gift_cards": self.server.demo_payments})
                return
            if path == "/payment" and self.server.demo_payments:
                request_id = parse_qs(urlsplit(self.path).query).get("order", [""])[0]
                row = payment_order(db, request_id)
                if not row:
                    self.reply(404, layout("Page not found", "<h1>Page not found</h1>"))
                elif (row["status"] == "cancelled" or row["expired"]) and not row["paid"]:
                    self.redirect(f"/?betaling=afbrudt&cancelled_order={request_id}#bestilling")
                elif row["paid"]:
                    self.redirect(receipt_url(row["receipt_token"]))
                else:
                    self.reply(200, payment_page(row))
                return
            if path in {"/pay", "/api/payment-status"} and self.server.demo_payments:
                row = payment_order(db, parse_qs(urlsplit(self.path).query).get("order", [""])[0])
                if row and row["payment"] != "qr":
                    row = None
                state = qr_payment.state(row)
                if path == "/api/payment-status":
                    self.json(200 if row else 404, {"state": state})
                else:
                    self.reply(200 if row else 404, layout("QR payment", qr_payment.phone(
                        row, state, money(row["total"]) if row else "",
                        receipt_url(row["receipt_token"]) if row else "")))
                return
            if path == "/betaling":
                session_id = parse_qs(urlsplit(self.path).query).get("session_id", [""])[0]
                row = None
                if self.server.stripe and session_id.startswith("cs_") and len(session_id) <= 160:
                    try:
                        row = payments.record_payment(db, payments.retrieve_checkout(session_id, self.server.stripe))
                    except (URLError, TimeoutError, ValueError):
                        self.reply(503, layout("Payment", "<h1>We could not verify payment</h1><p>Try reloading this page.</p>"))
                        return
                if row:
                    customer_memory.finalize(db, row["reference"])
                    db.commit()
                    self.redirect(receipt_url(row["receipt_token"]))
                else:
                    self.reply(400, layout("Payment", "<h1>Payment is unconfirmed</h1><p>Reload this page if you just paid.</p>"))
                return
            if path in ("/admin", "/admin/login"):
                session = self.session(db)
                if session:
                    if path == "/admin/login":
                        self.redirect("/admin")
                        return
                    query = parse_qs(urlsplit(self.path).query)
                    self.refresh_demo_data(db)
                    self.reply(200, staff_page(db, session["csrf"], selected=query.get("edit", [""])[0],
                                               saved=query.get("saved") == ["1"],
                                               selected_category=query.get("category", [""])[0]))
                    return
                if path == "/admin":
                    self.redirect("/admin/login")
                    return
                exists = db.execute("SELECT 1 FROM admin").fetchone()
                self.reply(200, self.login_view(exists))
                return
        self.reply(404, layout("Page not found", "<h1>Page not found</h1>"))

    def do_POST(self):
        path = urlsplit(self.path).path
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if self.headers.get("Sec-Fetch-Site") == "cross-site" or (
                origin and origin not in {f"http://{host}", f"https://{host}"}):
            self.json(403, {"error": "The request was rejected."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            maximum = maximum_form_size(path)
            if not 0 < size <= maximum:
                raise ValueError
            body = self.rfile.read(size)
            raw = body.decode()
        except (ValueError, UnicodeError):
            self.json(400, {"error": "Invalid form."})
            return
        if path == "/api/stripe-webhook" and self.server.stripe:
            try:
                event = payments.signed_event(body, self.headers.get("Stripe-Signature", ""), self.server.stripe)
                if event.get("type") == "checkout.session.completed":
                    with database(self.server.db_path) as db:
                        row = payments.record_payment(db, event["data"]["object"])
                        if row:
                            customer_memory.finalize(db, row["reference"])
                elif event.get("type") == "checkout.session.expired":
                    reference = event["data"]["object"]["metadata"]["order_reference"]
                    with database(self.server.db_path) as db:
                        db.execute("UPDATE orders SET status = 'cancelled' WHERE reference = ? AND payment = 'online' AND paid = 0",
                                   (reference,))
                        if db.execute("SELECT 1 FROM orders WHERE reference = ? AND status = 'cancelled'",
                                      (reference,)).fetchone():
                            club.release(db, reference)
            except (KeyError, ValueError, TypeError):
                self.json(400, {"error": "Webhook rejected."})
                return
            self.json(200, {"received": True})
            return
        if path == "/unsubscribe" and self.headers.get_content_type() == "application/x-www-form-urlencoded":
            try:
                token = parse_qs(raw, max_num_fields=2).get("mail", [""])[0]
            except ValueError:
                token = ""
            with database(self.server.db_path) as db:
                customer = newsletter.owner(db, token)
                if customer is not None and newsletter.subscribed(db, customer):
                    newsletter.record(db, customer, False, localization.translate("Unsubscribe", self.language()), self.language(), "link")
            self.reply(200, layout("Unsubscribe", newsletter.unsubscribe_view(valid=customer is not None, done=customer is not None)))
            return
        if path == "/book" and self.headers.get_content_type() == "application/x-www-form-urlencoded":
            try:
                form = {key: values[0] for key, values in parse_qs(raw, max_num_fields=8).items()}
            except ValueError:
                self.reply(400, layout("Book a table", "<h1>Invalid form.</h1>"))
                return
            with database(self.server.db_path) as db:
                db.write_lock()
                token, error, status = bookings.book(db, form)
                if token:
                    db.commit()
                    self.redirect(bookings.private_url(token))
                else:
                    self.reply(status, layout("Book a table", bookings.booking_view(db, form, error)))
            return
        if path in {"/events", "/event-request", "/pizza-school"} and self.headers.get_content_type() == "application/x-www-form-urlencoded":
            self.offer_form(path, raw)
            return
        if path == "/gift-cards" and self.server.demo_payments and self.headers.get_content_type() == "application/x-www-form-urlencoded":
            try:
                form = {key: values[0] for key, values in parse_qs(raw, max_num_fields=4).items()}
                with database(self.server.db_path) as db:
                    db.write_lock()
                    token = gifts.purchase(db, form)
                self.redirect(f"/gift-card-confirmation?gift={token}")
            except ValueError as error:
                self.reply(400, layout("Buy a gift card", gifts.purchase_view(str(error))))
            return
        if path == "/api/gift-preview" and self.server.demo_payments and self.headers.get_content_type() == "application/json":
            try:
                data = json.loads(raw)
                total = data.get("total") if isinstance(data, dict) else None
                if type(total) is not int or not 1 <= total <= 10**12:
                    raise ValueError("Check the order total before applying a gift card.")
                with database(self.server.db_path) as db:
                    _, credit = gifts.credit_for_order(db, data.get("code"), total)
                self.json(200, {"credit": credit, "due": total - credit})
            except ValueError as error:
                self.json(400, {"error": str(error)})
            return
        if path in {"/api/customer-memory/status", "/api/customer-memory/prepare", "/api/customer-memory/lookup",
                    "/api/customer-memory/forget"}:
            if self.headers.get_content_type() != "application/json":
                self.json(415, {"error": "Invalid form."})
                return
            try:
                form = json.loads(raw)
            except ValueError:
                form = {}
            form = form if isinstance(form, dict) else {}
            token = self.checkout_token(form)
            key = customer_memory.browser_key(token)
            with database(self.server.db_path) as db:
                if path.endswith("/lookup"):
                    self.json(200, {"name": customer_memory.lookup(db, key, form.get("phone", ""))})
                elif path.endswith("/status"):
                    self.json(200, customer_memory.status(db, key))
                elif path.endswith("/prepare"):
                    db.write_lock()
                    token = customer_memory.prepare(db, token)
                    db.commit()
                    self.json(200, {"browser": token}, {"Set-Cookie": self.checkout_cookie(token, customer_memory.RETENTION)})
                else:
                    if key:
                        db.write_lock()
                        customer_memory.forget(db, key)
                        db.commit()
                    self.json(200, {}, {"Set-Cookie": self.checkout_cookie()})
            return
        if path in {"/api/club/me", "/api/club/signup", "/api/club/login", "/api/club/logout", "/api/club/delete",
                    "/api/club/confirm", "/api/club/resend", "/api/club/spin",
                    "/api/club/newsletter", "/api/club/data", "/api/club/exchange", "/api/club/birthday"}:
            if self.headers.get_content_type() != "application/json":
                self.json(415, {"error": "Invalid form."})
                return
            # Like the chat, a refusal uses status 200 so that the browser can always read it.
            try:
                form = json.loads(raw)
                if not isinstance(form, dict):
                    raise ValueError("Check your account details.")
                self.json(200, self.customer_account(path.rsplit("/", 1)[-1], form))
            except json.JSONDecodeError:
                self.json(200, {"error": "Check your account details."})
            except ValueError as error:
                self.json(200, {"error": str(error)})
            return
        if path == "/api/order-receipt" and self.headers.get_content_type() == "application/json":
            # A browser that lost the answer to its order asks again with the order's secret id.
            try:
                reference = json.loads(raw)["request_id"]
                if not isinstance(reference, str):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                self.json(400, {"error": "Invalid form."})
                return
            with database(self.server.db_path) as db:
                row = db.execute("""SELECT reference, total, pickup_at, receipt_token, gift_amount, fulfilment, delivery_fee,
                                           discount_amount FROM orders
                    WHERE request_id = ? AND (payment NOT IN ('online', 'demo', 'qr') OR paid = 1)""", (reference,)).fetchone()
                self.json(200 if row else 404, receipt_data(row, location.summary(db), delivery.settings(db)["minutes"]) if row else {})
            return
        if path == "/api/chat" and self.headers.get_content_type() == "application/json":
            # Chat answers always use status 200: Streamlit Cloud hides error bodies.
            try:
                message, history, language = chat_request(json.loads(raw))
            except (ValueError, TypeError):
                self.json(200, {"error": "Write a question of up to 1000 characters."})
                return
            address = self.client_address[0]
            if self.server.trusted_local_proxy:
                address = self.headers.get("X-Nordic-Client", address)
            if not self.server.allow_chat(address):
                self.json(200, {"error": "Too many questions. Try again in a few minutes."})
                return
            try:
                with database(self.server.db_path) as db:
                    self.json(200, {"reply": chatbot_reply(db, message, history, language)})
            except ChatUnavailable as error:
                self.json(200, {"error": str(error)})
            return
        if path == "/api/orders" and self.headers.get_content_type() == "application/json":
            try:
                self.order(json.loads(raw))
            except (ValueError, TypeError):
                self.json(400, {"error": "Check your contact details and cart."})
            return
        if path == "/payment" and self.server.demo_payments and self.headers.get_content_type() == "application/x-www-form-urlencoded":
            try:
                fields = parse_qs(raw, max_num_fields=3)
                request_id = fields.get("order", [""])[0]
                decision = fields.get("decision", [""])[0]
                on_phone = fields.get("from", [""])[0] == "phone"
                if decision not in {"pay", "cancel"}:
                    raise ValueError
            except ValueError:
                self.json(400, {"error": "Invalid form."})
                return
            with database(self.server.db_path) as db:
                db.write_lock()
                row = payment_order(db, request_id)
                if not row:
                    self.json(404, {"error": "Page not found."})
                    return
                if not row["paid"]:
                    if decision == "cancel" or row["status"] == "cancelled" or row["expired"]:
                        db.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (row["id"],))
                        club.release(db, row["reference"])
                        db.commit()
                        if on_phone:
                            self.redirect(f"/pay?{urlencode({'order': request_id})}")
                            return
                        self.redirect(f"/?betaling=afbrudt&cancelled_order={request_id}#bestilling")
                        return
                    order_tracking.start_demo(db, row, operations.settings(db)["lead"])
                    customer_memory.finalize(db, row["reference"])
            self.redirect(f"/pay?{urlencode({'order': request_id})}" if on_phone else receipt_url(row["receipt_token"]))
            return
        if path not in {"/admin/login", "/admin/logout", "/admin/menu", "/admin/menu-edit", "/admin/menu-create", "/admin/menu-category", "/admin/menu-monthly", "/admin/menu-preorder",
                        "/admin/status", "/admin/pause", "/admin/hours", "/admin/special-hours", "/admin/delivery",
                        "/admin/bookings/settings", "/admin/bookings/status", "/admin/bookings/move", "/admin/location", "/admin/allergens",
                        "/admin/showcase/photo", "/admin/showcase/review", "/admin/showcase/social",
                        "/admin/gift-cards/redeem", "/admin/gift-cards/find", "/admin/club", "/admin/newsletter",
                        "/admin/events", "/admin/school"}:
            self.json(404, {"error": "Page not found."})
            return
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.json(415, {"error": "Invalid form."})
            return
        try:
            form = {key: values[0] for key, values in parse_qs(raw, max_num_fields=32).items()}
        except ValueError:
            self.json(400, {"error": "Invalid form."})
            return
        with database(self.server.db_path) as db:
            if path == "/admin/login":
                self.login(db, form)
                return
            session = self.session(db)
            if not session or not secrets.compare_digest(form.get("csrf", "").encode(), session["csrf"].encode()):
                self.json(403, {"error": "You do not have access to this action."})
                return
            if path == "/admin/logout":
                db.execute("DELETE FROM sessions WHERE token = ?", (session["token"],))
                self.redirect("/admin/login", self.cookie())
                return
            db.write_lock()
            if path.startswith("/admin/gift-cards/"):
                try:
                    if path.endswith("/redeem"):
                        if not self.server.demo_payments:
                            raise ValueError("Gift cards unavailable")
                        card_id = gifts.redeem(db, form)
                    else:
                        card = gifts.card_for(db, form.get("code", ""))
                        if not card:
                            raise ValueError("Gift card not found.")
                        card_id = card["id"]
                except ValueError as error:
                    self.reply(400, admin_page(gifts.admin_view(db, session["csrf"], error=str(error))))
                    return
                db.commit()
                saved = "&saved=1" if path.endswith("/redeem") else ""
                self.redirect(f"/admin/gift-cards?card={card_id}{saved}#gift-history")
                return
            if path == "/admin/newsletter":
                sending = form.get("action") == "send"
                try:
                    if sending:
                        newsletter.send(db, form)
                    else:
                        newsletter.draft(form)
                except ValueError as error:
                    self.reply(400, admin_page(newsletter.admin_view(db, session["csrf"], form, error=str(error))))
                    return
                if sending:
                    db.commit()
                    self.redirect("/admin/newsletter?sent=1")
                else:
                    self.reply(200, admin_page(newsletter.admin_view(db, session["csrf"], form, preview=True)))
                return
            if path in {"/admin/events", "/admin/school"}:
                module = events if path == "/admin/events" else school
                try:
                    module.update(db, form)
                except ValueError as error:
                    self.reply(400, admin_page(module.admin_view(db, session["csrf"], error=str(error), form=form)))
                    return
                db.commit()
                self.redirect(path + "?saved=1")
                return
            if path == "/admin/club":
                try:
                    wheel.update(db, form)
                except ValueError as error:
                    self.reply(400, admin_page(club_admin.view(db, session["csrf"], error=str(error), form=form)))
                    return
                db.commit()
                self.redirect("/admin/club?saved=1")
                return
            if path.startswith("/admin/showcase/"):
                section = path.rsplit("/", 1)[-1]
                update, anchor = {
                    "photo": (showcase.update_photo, "manage-photos"),
                    "review": (showcase.update_review, "manage-reviews"),
                    "social": (showcase.update_social, "manage-social"),
                }[section]
                try:
                    update(db, form)
                except ValueError as error:
                    self.reply(400, admin_page(showcase.admin_view(db, session["csrf"], error=str(error))))
                    return
                db.commit()
                self.server.refresh_footer(db)
                self.redirect(f"/admin/showcase?saved=1#{anchor}")
                return
            if path == "/admin/allergens":
                item = form.get("item", "")
                try:
                    allergens.save(db, form)
                except ValueError as error:
                    self.reply(400, admin_page(allergens.admin_view(db, session["csrf"], item, error=str(error))))
                    return
                db.commit()
                self.redirect(f"/admin/allergens?item={item}&saved=1")
                return
            if path == "/admin/bookings/move":
                try:
                    bookings.move_booking(db, form)
                except ValueError as error:
                    self.reply(409, admin_page(bookings.management_view(
                        db, session["csrf"], form | {"move": form.get("reference", "")},
                        str(error))))
                    return
                db.commit()
                query = {key: form[key] for key in booking_filters.KEYS if form.get(key)}
                self.redirect("/admin/bookings?" + urlencode(query | {"moved": "1"}) + "#booking-floor")
                return
            if path in {"/admin/bookings/settings", "/admin/bookings/status"}:
                try:
                    if path == "/admin/bookings/settings":
                        bookings.change_settings(db, form)
                    else:
                        bookings.change_status(db, form)
                except ValueError as error:
                    self.reply(400, admin_page(bookings.management_view(
                        db, session["csrf"], form, str(error))))
                    return
                db.commit()
                if path == "/admin/bookings/settings":
                    self.redirect("/admin/bookings?saved=1#booking-settings")
                else:
                    query = urlencode({key: form[key] for key in booking_filters.KEYS if form.get(key)})
                    self.redirect("/admin/bookings" + ("?" + query if query else ""))
                return
            if path == "/admin/status":
                row = db.execute("""SELECT status, paid, payment, reference FROM orders WHERE id = ?
                                 AND (payment NOT IN ('online', 'demo', 'qr') OR paid = 1)""",
                                 (form.get("order"),)).fetchone()
                status = form.get("status")
                if not row or status not in STATUS[row["status"]][1] or (
                        status == "cancelled" and row["payment"] == "online" and row["paid"]):
                    self.json(409, {"error": "The order status has changed. Reload the admin page."})
                    return
                if status == "cancelled":
                    gifts.return_order_credit(db, row["reference"])
                    club.release(db, row["reference"])
                elif status == "completed":
                    club.spend(db, row["reference"])
                    points.earn(db, row["reference"])
                # Card and cash are paid at the counter when the guest picks the order up.
                db.execute("""UPDATE orders SET status = ?, paid = CASE WHEN ? = 'completed' THEN 1 ELSE paid END
                              WHERE id = ?""", (status, status, form["order"]))
            elif path == "/admin/pause":
                if form.get("paused") not in {"0", "1"}:
                    self.json(400, {"error": "Invalid ordering status."})
                    return
                db.execute("UPDATE shop_settings SET paused = ? WHERE id = 1", (int(form["paused"]),))
            elif path in {"/admin/menu-category", "/admin/menu-create"}:
                category_action = path == "/admin/menu-category"
                try:
                    if category_action:
                        query = {"category": catalog.add_category(db, form.get("category_name", ""))}
                    else:
                        query = {"edit": catalog.create_dish(db, form)}
                except ValueError as error:
                    draft = ({"category_name": form.get("category_name", "")} if category_action else
                             {field: form.get(field, "") for field in ("name", "description", "price", "category", "create_id")})
                    self.reply(400, staff_page(db, session["csrf"], str(error), menu_draft=draft))
                    return
                db.commit()
                self.redirect("/admin?" + urlencode(query | {"saved": 1}) + "#menu-admin")
                return
            elif path in ("/admin/hours", "/admin/special-hours", "/admin/menu-edit", "/admin/menu-monthly",
                          "/admin/menu-preorder", "/admin/location", "/admin/delivery"):
                try:
                    if path == "/admin/hours":
                        operations.update_hours(db, form)
                    elif path == "/admin/delivery":
                        delivery.update(db, form)
                    elif path == "/admin/special-hours":
                        operations.update_special_hours(db, form)
                    elif path == "/admin/location":
                        location.save(db, form)
                    elif path == "/admin/menu-monthly":
                        monthly.save(db, form)
                    elif path == "/admin/menu-preorder":
                        preorder.save(db, form)
                    else:
                        catalog.update(db, form)
                except ValueError as error:
                    self.reply(400, staff_page(db, session["csrf"], str(error), selected=form.get("item", "")))
                    return
                db.commit()
                if path == "/admin/menu-edit":
                    self.redirect(f'/admin?saved=1&edit={form["item"]}#menu-admin')
                elif path == "/admin/menu-monthly":
                    self.redirect("/admin?" + urlencode({"saved": 1, "category": monthly.CATEGORY}) + "#menu-admin")
                elif path == "/admin/menu-preorder":
                    self.redirect("/admin?" + urlencode({"saved": 1, "category": catalog.load(db)[form["item"]]["category"]}) + "#menu-admin")
                elif path == "/admin/location":
                    self.server.refresh_footer(db)
                    self.redirect("/admin?saved=1#location-admin")
                elif path == "/admin/delivery":
                    self.redirect("/admin?saved=1#service")
                else:
                    self.redirect("/admin?saved=1#service")
                return
            else:
                item, available = form.get("item"), form.get("available")
                if item not in catalog.load(db) or available not in {"0", "1"}:
                    self.json(400, {"error": "Invalid menu item."})
                    return
                if available == "1":
                    db.execute("DELETE FROM sold_out WHERE item_id = ?", (item,))
                else:
                    db.execute("INSERT INTO sold_out VALUES (?) ON CONFLICT DO NOTHING", (item,))
                db.commit()
                self.redirect(f"/admin?saved=1&edit={item}#menu-admin")
                return
            db.commit()
            self.redirect("/admin")

    def offer_page(self, db, path, query):
        """The pages for events, the pizza school and the dough kit, for guests and staff."""
        if path.startswith("/admin/"):
            session = self.session(db)
            if not session:
                self.redirect("/admin/login")
                return
            module = events if path == "/admin/events" else school
            self.reply(200, admin_page(module.admin_view(db, session["csrf"], saved=query.get("saved") == "1")))
        elif path == "/events":
            self.reply(200, layout("Events & catering", events.form_view()))
        elif path == "/pizza-school":
            self.reply(200, layout("Pizza school", school.page(db, query, gift_cards=self.server.demo_payments)))
        elif path == "/dough-kit":
            self.reply(200, layout("Dough kit", preorder.page(db)))
        else:
            event = path == "/event-request"
            row = events.by_token(db, query.get("request")) if event else school.by_token(db, query.get("booking"))
            title = "Your event enquiry" if event else "Pizza school"
            if not row:
                self.reply(404, layout(title, "<h1>Page not found</h1>"))
                return
            view = events.request_view if event else school.confirmation_view
            self.reply(200, layout(title, view(row, location.view(location.load(db), compact=True))))

    def offer_form(self, path, raw):
        """A guest's event enquiry, their answer to an offer, or a pizza school booking."""
        try:
            form = {key: values[0] for key, values in parse_qs(raw, max_num_fields=12).items()}
        except ValueError:
            self.reply(400, layout("Page not found", "<h1>Invalid form.</h1>"))
            return
        with database(self.server.db_path) as db:
            db.write_lock()
            row = events.by_token(db, form.get("request")) if path == "/event-request" else None
            if path == "/event-request" and not row:
                self.reply(404, layout("Your event enquiry", "<h1>Page not found</h1>"))
                return
            try:
                if path == "/events":
                    target = events.private_url(events.send(db, form))
                elif path == "/event-request":
                    events.answer(db, row, form)
                    target = events.private_url(row["token"])
                else:
                    target = school.private_url(school.book(db, form, gift_cards=self.server.demo_payments))
            except ValueError as error:
                if path == "/events":
                    page = layout("Events & catering", events.form_view(form, str(error)))
                elif path == "/event-request":
                    page = layout("Your event enquiry", events.request_view(
                        row, location.view(location.load(db), compact=True), str(error)))
                else:
                    page = layout("Pizza school", school.page(db, form, str(error), gift_cards=self.server.demo_payments))
                self.reply(400, page)
                return
            db.commit()
        self.redirect(target)

    def allow_customer(self, email=""):
        """Limit guesses per account and per address, apart from the admin login's limit."""
        address = self.client_address[0]
        if self.server.trusted_local_proxy:
            address = self.headers.get("X-Nordic-Client", address)
        # A whole class can share one address, so the address gets more room than the account.
        if not self.server.allow_login(("club", address), 40) or (
                email and not self.server.allow_login(("club-account", email))):
            raise ValueError("Too many attempts. Try again shortly.")

    def account_view(self, db, customer):
        """The account with dish names in the page's language."""
        account = club.account(db, customer)
        menu = catalog.load(db)
        for order in account["orders"]:
            for item in order["items"]:
                if item["dish_id"] in menu:
                    item["name"] = self.menu_text(menu[item["dish_id"]], "name", self.language())
        account["rewards"] = [
            reward | {"item": self.menu_text(menu[reward["item_id"]], "name", self.language())}
            if reward["item_id"] else reward
            for reward in account["rewards"] if not reward["item_id"] or reward["item_id"] in menu]
        return account

    def customer_account(self, action, form):
        """Handle a customer club request. A ValueError holds the message for the guest."""
        # In the body, not in a header: Streamlit Cloud's proxy drops the app's own headers.
        token = form.pop("session", None)
        if action == "me":
            with database(self.server.db_path) as db:
                customer = club.signed_in(db, token)
                return self.account_view(db, customer) if customer else {"signed_in": False}
        test_account = (self.server.classroom_demo and action in {"login", "signup"}
                        and club.email_key(form.get("email")) == club.TEST_EMAIL)
        if test_account:
            provision_test_customer(self.server.db_path)
        if action == "signup":
            self.allow_customer()
            name, email, password = club.account_details(form)
            salt = secrets.token_bytes(16)
            digest = password_digest(password, salt)
            with database(self.server.db_path) as db:
                db.write_lock()
                customer_id = club.sign_up(db, name, email, salt, digest, self.language())
                newsletter.record(db, customer_id, form.get("newsletter") == "1",
                                  localization.translate(newsletter.CONSENT, self.language()), self.language(), "signup")
                return {"session": club.start_session(db, customer_id)}
        if action == "logout":
            with database(self.server.db_path) as db:
                club.end_session(db, token)
            return {}
        if action == "confirm":
            with database(self.server.db_path) as db:
                club.confirm(db, form.get("token"))
            return {}
        if action in {"resend", "spin", "newsletter", "data", "exchange", "birthday"}:
            with database(self.server.db_path) as db:
                # The lock makes a second click wait, and then get the prize of the first.
                db.write_lock()
                customer = club.signed_in(db, token)
                if not customer:
                    raise ValueError("Sign in to your account first.")
                if action == "newsletter":
                    granted = form.get("granted")
                    if type(granted) is not bool:
                        raise ValueError("Invalid form.")
                    if granted != newsletter.subscribed(db, customer["id"]):
                        newsletter.record(db, customer["id"], granted, localization.translate(
                            newsletter.CONSENT if granted else "Unsubscribe", self.language()), self.language(), "account")
                    return {}
                if action == "exchange":
                    club.exchange(db, customer, form.get("points"))
                    return {}
                if action == "birthday":
                    birthday.save(db, customer, form)
                    return {}
                if action == "data":
                    return privacy.export(db, customer)
                if action == "spin":
                    return {"prize": club.spin(db, customer)}
                if not self.server.allow_login(("club-mail", customer["id"])):
                    raise ValueError("Too many attempts. Try again shortly.")
                club.send_confirmation(db, customer["id"])
            return {}
        password = form.get("password")
        if not isinstance(password, str) or not 1 <= len(password) <= 256:
            password = ""
        if test_account:
            # Accept the test login as shown on the page, even when copied with spaces.
            password = password.strip()
        with database(self.server.db_path) as db:
            if action == "login":
                # Everyone shares the test account, so its guesses are only limited per address.
                self.allow_customer("" if test_account else club.email_key(form.get("email")))
                customer = club.by_email(db, form.get("email"))
                refusal = "Incorrect email or password."
            else:
                customer = club.signed_in(db, token)
                if not customer:
                    raise ValueError("Sign in to your account first.")
                self.allow_customer(customer["email_key"])
                refusal = "Incorrect password."
            # Hash the password for unknown addresses too, so the answer takes the same time.
            digest = password_digest(password, customer["salt"] if customer else b"unknown customer")
            if not customer or not secrets.compare_digest(customer["digest"], digest):
                raise ValueError(refusal)
            db.write_lock()
            if action == "login":
                return {"session": club.start_session(db, customer["id"])}
            club.delete_account(db, customer["id"])
            return {}

    def login_view(self, provisioned, error=""):
        return login_page(provisioned, error, classroom_demo=self.server.classroom_demo,
                          email_login=supabase_api.auth() is not None)

    def login(self, db, form):
        admin = db.execute("SELECT * FROM admin").fetchone()
        address = self.client_address[0]
        if self.server.trusted_local_proxy:
            address = self.headers.get("X-Nordic-Client", address)
        if not self.server.allow_login(address):
            self.reply(429, self.login_view(admin, "Too many attempts. Try again shortly."))
            return
        password = form.get("password", "")
        given = form.get("username", "").strip()
        demo_account = self.server.classroom_demo and given.casefold() == CLASSROOM_USERNAME.casefold()
        if self.server.classroom_demo:
            # Accept the demo login as shown on the page, even when copied with spaces.
            password = password.strip()
        classroom_email = str(setting("NORDIC_CLASSROOM_EMAIL")).strip().casefold() if demo_account else ""
        auth = supabase_api.auth()
        if auth and not (demo_account and not classroom_email):
            # Supabase Auth checks the password; the staff table says who may use admin.
            email = classroom_email or given.casefold()
            staff = db.execute("SELECT role FROM staff WHERE email = ? AND active = 1", (email,)).fetchone() if (
                "@" in email and len(email) <= 254 and 1 <= len(password) <= 256) else None
            try:
                confirmed = auth.sign_in(email, password) if staff else None
            except SupabaseError:
                self.reply(503, self.login_view(admin, "The login service is unavailable. Try again shortly."))
                return
            if not staff or confirmed != email:
                self.reply(401, self.login_view(admin, "Incorrect username or password."))
                return
            self.start_session(db, email, staff["role"])
            return
        username = CLASSROOM_USERNAME if self.server.classroom_demo else "admin"
        if self.server.classroom_demo:
            given = given.casefold()
            username = username.casefold()
        if not admin or not 1 <= len(password) <= 256 or given != username or not secrets.compare_digest(
                admin["digest"], password_digest(password, admin["salt"])):
            self.reply(401, self.login_view(admin, "Incorrect username or password."))
            return
        self.start_session(db, None, "owner")

    def start_session(self, db, email, role):
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires <= ?", (int(time.time()),))
        db.execute("INSERT INTO sessions (token, csrf, expires, email, role) VALUES (?, ?, ?, ?, ?)", (
            sha256(token.encode()).hexdigest(), secrets.token_urlsafe(24), int(time.time()) + SESSION_SECONDS,
            email, role))
        db.commit()
        self.redirect("/admin", self.cookie(token, SESSION_SECONDS))

    def order(self, payload):
        if not isinstance(payload, dict):
            raise ValueError
        payment = payload.get("payment", "card")
        allowed = {"card", "cash"}
        if self.server.stripe:
            allowed.add("online")
        if self.server.demo_payments:
            allowed.update(DEMO_METHODS)
        if not isinstance(payment, str) or payment not in allowed:
            raise ValueError
        name, phone, note, request_id = (payload.get(key, "") for key in ("name", "phone", "note", "request_id"))
        if not all(isinstance(value, str) for value in (name, phone, note, request_id)):
            raise ValueError
        name, phone, note = name.strip(), phone.strip(), note.strip()
        if (not 1 <= len(name) <= 80 or not 7 <= sum(ch.isascii() and ch.isdigit() for ch in phone) <= 15
                or len(phone) > 30 or any(ch not in "0123456789+ ()-" for ch in phone)
                or len(note) > 300 or not (20 <= len(request_id) <= 80 and request_id.isascii()
                                         and request_id.replace("-", "").isalnum())):
            raise ValueError
        quantities = payload.get("items")
        if not isinstance(quantities, dict) or not quantities or len(quantities) > 40:
            raise ValueError
        for item_id, count in quantities.items():
            if not 1 <= len(item_id) <= 220 or type(count) is not int or not 1 <= count <= 20:
                raise ValueError
        expected_total = payload.get("expected_total")
        if expected_total is not None and (type(expected_total) is not int or expected_total < 0):
            raise ValueError
        scheduled = payload.get("pickup_at", "")
        if not isinstance(scheduled, str) or len(scheduled) > 35:
            raise ValueError
        raw_code = payload.get("gift_code", "")
        if not isinstance(raw_code, str) or len(raw_code) > 32:
            raise ValueError
        gift_code = gifts.normalize(raw_code)
        expected_gift = payload.get("expected_gift")
        if gift_code and (not self.server.demo_payments or payment not in {"card", "cash"}):
            self.json(400, {"error": "Gift cards can be combined with cash or card at pickup."})
            return
        if gift_code and (type(expected_gift) is not int or expected_gift <= 0):
            raise ValueError
        reward_id, expected_discount = payload.get("reward_id"), payload.get("expected_discount")
        if reward_id is not None:
            if any(type(value) is not int or value <= 0 for value in (reward_id, expected_discount)):
                raise ValueError
            if payment == "online":
                # Stripe is charged per item, and the paid amount must match the order exactly.
                self.json(400, {"error": "Discounts cannot be used with online payment."})
                return
        fulfilment = payload.get("fulfilment", "pickup")
        address = payload.get("delivery_address", "") if fulfilment == "delivery" else ""
        if fulfilment not in {"pickup", "delivery"} or not isinstance(address, str) or len(address) > 400:
            raise ValueError
        address = " ".join(address.split())
        digest = request_hash(name, phone, note, payment, quantities, scheduled, gift_code, address, reward_id)
        with database(self.server.db_path) as db:
            db.write_lock()
            existing = db.execute("SELECT * FROM orders WHERE request_id = ?",
                                  (request_id,)).fetchone()
            if existing:
                if existing["payment"] in DEMO_METHODS | {"online"} and existing["status"] == "cancelled" and not existing["paid"]:
                    self.json(409, {"error": "This payment is no longer active. Start a new checkout."})
                    return
                previous = existing["request_hash"] or request_hash(
                    existing["name"], existing["phone"], existing["note"], existing["payment"],
                    {item["id"]: item["quantity"] for item in json.loads(existing["items"])})
                if previous != digest:
                    self.json(409, {"code": "existing_order",
                                    "error": "Use the original payment details to finish the pending checkout."})
                    return
                reference, total, payment = existing["reference"], existing["total"], existing["payment"]
                items = json.loads(existing["items"])
                pickup, receipt_token = existing["pickup_at"], existing["receipt_token"]
                credit, fee = existing["gift_amount"], existing["delivery_fee"]
                discount = existing["discount_amount"]
                address = existing["delivery_address"] or ""
            else:
                menu = catalog.load(db)
                try:
                    items = [menu_options.resolve(menu, key, count) for key, count in quantities.items()]
                except menu_options.UnavailableRemoval:
                    self.json(409, {"code": "menu_options_changed",
                                    "error": "Ingredient options changed. Review your cart before ordering."})
                    return
                total = sum(item["price"] * item["quantity"] for item in items)
                if expected_total is not None and expected_total != total:
                    self.json(409, {"code": "price_changed", "error": "A menu price changed. Review your updated total."})
                    return
                try:
                    fulfilment, address, fee = delivery.check(
                        {"fulfilment": fulfilment, "delivery_address": address}, delivery.settings(db), total)
                except ValueError as error:
                    self.json(409, {"code": "delivery_unavailable", "error": str(error)})
                    return
                customer = club.signed_in(db, payload.get("session"))
                reward, discount = None, 0
                if reward_id:
                    try:
                        reward = club.usable(db, customer, reward_id, phone)
                        discount = club.discount(reward, items)
                        if discount != expected_discount:
                            raise ValueError("Your discount changed. Review your order again.")
                    except ValueError as error:
                        self.json(409, {"code": "reward_changed", "error": str(error)})
                        return
                # The delivery fee is part of what the guest pays, and is not discounted.
                total += fee - discount
                window = self.pickup_availability(db)
                if scheduled:
                    if scheduled not in window["scheduled_slots"]:
                        self.json(409, {"code": "pickup_unavailable",
                                        "error": "This pickup time is no longer available. Choose another time."})
                        return
                    pickup = scheduled
                else:
                    if not window["available"]:
                        self.json(409, {"code": "pickup_unavailable", "error": window["message"]})
                        return
                    pickup = window["pickup_at"]
                try:
                    monthly.check(db, menu, items, pickup)
                except ValueError as error:
                    self.json(409, {"code": "monthly_unavailable", "error": str(error)})
                    return
                try:
                    preorder.check(db, items, pickup)
                except ValueError as error:
                    self.json(409, {"code": "preorder_unavailable", "error": str(error)})
                    return
                receipt_token = secrets.token_hex(24)
                unavailable = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
                if any(unavailable.intersection(item["components"]) for item in items):
                    self.json(409, {"error": "An item sold out. Review your updated cart."})
                    return
                reference = secrets.token_hex(5).upper()
                credit = 0
                if gift_code:
                    try:
                        card, credit = gifts.credit_for_order(db, gift_code, total)
                    except ValueError as error:
                        self.json(409, {"code": "gift_changed", "error": str(error)})
                        return
                    if credit != expected_gift:
                        self.json(409, {"code": "gift_changed", "error": "The gift card balance changed. Review your order again."})
                        return
                    gifts.debit(db, card, credit, "order:" + reference, "Used on an order", reference)
                db.execute("""INSERT INTO orders
                    (reference, request_id, name, phone, note, items, total, payment, request_hash, pickup_at, receipt_token,
                     gift_amount, fulfilment, delivery_address, delivery_fee,
                     customer_id, reward_id, discount_amount, discount_label)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (reference, request_id, name, phone, note, json.dumps(items, ensure_ascii=False), total,
                     payment, digest, pickup, receipt_token, credit, fulfilment, address, fee,
                     customer["id"] if customer else None, reward["id"] if reward else None, discount,
                     club.LABELS[reward["source"]] if reward else ""))
                if reward:
                    club.reserve(db, reward, phone, reference)
                if customer:
                    club.remember_order(db, customer["id"], phone)
                if payload.get("remember_checkout") is True:
                    browser = customer_memory.browser_key(self.checkout_token(payload))
                    customer_memory.request_save(db, browser, reference)
                    customer_memory.finalize(db, reference)
            details = location.summary(db)
            minutes = delivery.settings(db)["minutes"]
            db.commit()
        result = {"reference": reference, "total": total, "pickup_at": pickup, "gift_amount": credit, "discount_amount": discount,
                  "fulfilment": "delivery" if fee or address else "pickup", "delivery_fee": fee}
        if result["fulfilment"] == "delivery" and pickup:
            result["arrives_at"] = delivery.arrival(pickup, minutes)
        if payment in DEMO_METHODS and not (existing and existing["paid"]):
            result["checkout"] = "/payment?order=" + request_id
        if payment == "online" and not (existing and existing["paid"]):
            if not self.server.stripe:
                self.json(503, {"error": "Online payment is temporarily unavailable."})
                return
            try:
                charged = items + ([{"name": "Delivery", "price": fee, "quantity": 1}] if fee else [])
                result["checkout"] = payments.start_checkout(reference, charged, self.server.stripe)
            except (URLError, TimeoutError, ValueError, KeyError):
                self.json(502, {"error": "Could not open checkout. Try again or pay at pickup."})
                return
        if "checkout" not in result:
            result["receipt_url"] = receipt_url(receipt_token)
            result["location"] = details
        self.json(200 if existing else 201, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8030)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--set-admin", action="store_true")
    parser.add_argument("--move-images-to-storage", action="store_true",
                        help="Upload images kept in the database to Supabase Storage.")
    parser.add_argument("--secure-cookie", action="store_true", help="Use behind HTTPS.")
    parser.add_argument("--demo-payments", action="store_true", help="Enable simulated card and QR checkout on loopback only.")
    args = parser.parse_args()
    demo_payments = args.demo_payments or str(setting("NORDIC_DEMO_PAYMENTS")) == "1"
    if demo_payments and args.host not in {"127.0.0.1", "localhost"}:
        parser.error("Demo payments are limited to the local preview.")
    classroom_demo = str(setting("NORDIC_CLASSROOM_DEMO")) == "1"
    if classroom_demo and args.set_admin:
        parser.error("The classroom demo has a predefined admin account.")
    url = setting("SUPABASE_DATABASE_URL")
    if not url:
        parser.error("Set SUPABASE_DATABASE_URL in .streamlit/secrets.toml or in your environment.")
    with restaurant_database(url, classroom_demo) as target:
        initialize(target)
        configure_supabase(target, classroom_demo)
        if args.move_images_to_storage:
            print(f"Moved {move_images_to_storage(target)} images to Supabase Storage.")
            return
        if args.set_admin:
            password = getpass("New admin password (at least 12 characters): ")
            if not 12 <= len(password) <= 256 or password != getpass("Repeat the password: "):
                parser.error("Passwords must match and have 12 to 256 characters.")
            set_password(target, password)
            print("The admin password was saved.")
            return
        provision_admin(target, setting("NORDIC_ADMIN_PASSWORD"), classroom_demo=classroom_demo)
        with RestaurantServer((args.host, args.port), target, args.secure_cookie, demo_payments,
                              classroom_demo=classroom_demo) as server:
            print(f"Nordic Napels is running at http://{args.host}:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    if st is not None and st.runtime.exists():
        st.title("Nordic Napels")
        st.code("streamlit run main.py", language="bash")
    else:
        main()
