"""Ordering and administration for a single restaurant."""

import argparse
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime
from getpass import getpass
from hashlib import scrypt, sha256
from html import escape
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from urllib.parse import parse_qs, urlsplit
from urllib.error import URLError

import payments
import operations
import localization
import menu_options

try:
    import streamlit as st
except ImportError:
    st = None

ROOT = Path(__file__).resolve().parent
MENU = {item["id"]: item for item in json.loads((ROOT / "menu.json").read_text(encoding="utf-8"))}
STATUS = {
    "new": ("New", {"accepted": "Accept order", "cancelled": "Cancel order"}),
    "accepted": ("Preparing", {"ready": "Mark ready", "cancelled": "Cancel order"}),
    "ready": ("Ready", {"completed": "Mark picked up", "cancelled": "Cancel order"}),
    "completed": ("Picked up", {}),
    "cancelled": ("Cancelled", {}),
}
DEMO_METHODS = {"demo", "qr"}
SESSION_SECONDS = 8 * 3600


@contextmanager
def database(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(path):
    with database(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS admin (
                id INTEGER PRIMARY KEY CHECK (id = 1), salt BLOB NOT NULL, digest BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires INTEGER NOT NULL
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
            CREATE TABLE IF NOT EXISTS shop_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1), hours TEXT NOT NULL,
                lead INTEGER NOT NULL, paused INTEGER NOT NULL DEFAULT 0
            );
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(orders)")}
        if "request_hash" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN request_hash TEXT")
        if "pickup_at" not in columns:
            db.execute("ALTER TABLE orders ADD COLUMN pickup_at TEXT")
        db.execute("INSERT OR IGNORE INTO shop_settings VALUES (1, ?, 25, 0)", (json.dumps(operations.DEFAULT_HOURS),))


def request_hash(name, phone, note, payment, quantities):
    data = json.dumps([name, phone, note, payment, quantities], sort_keys=True, ensure_ascii=False)
    return sha256(data.encode()).hexdigest()


def password_digest(password, salt):
    return scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)


def set_password(path, password):
    salt = secrets.token_bytes(16)
    with database(path) as db:
        db.execute("REPLACE INTO admin VALUES (1, ?, ?)", (salt, password_digest(password, salt)))
        db.execute("DELETE FROM sessions")


def money(cents):
    return f"{cents:,}".replace(",", ".") + " VND"


def layout(title, body):
    languages = '''<nav class="drawer-languages" aria-label="Language">
      <a href="?lang=en" lang="en" title="English"><span class="visually-hidden">English</span></a>
      <a href="?lang=da" lang="da" title="Dansk"><span class="visually-hidden">Dansk</span></a>
      <a href="?lang=vi" lang="vi" title="Tiếng Việt"><span class="visually-hidden">Tiếng Việt</span></a>
    </nav>''' if title == "Admin" else ""
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{escape(title)} | Ovn &amp; Bord</title><link rel="stylesheet" href="/style.css"></head>
    <body><header class="site-head"><div class="wrap mast"><a class="brand" href="/">OVN<span>&</span>BORD</a>
    <a href="/">Back to menu</a></div></header><main class="wrap staff">{languages}{body}</main></body></html>'''


def login_page(provisioned, error=""):
    message = f'<p role="alert" class="error">{escape(error)}</p>' if error else ""
    form = '''<form action="/admin/login" method="post">
      <label>Username<input name="username" autocomplete="username" required maxlength="40"></label>
      <label>Password<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label>
      <button>Log in</button></form>'''
    if not provisioned:
        form = '<p>Set up the admin account from the project folder with <code>python app.py --set-admin</code>.</p>'
    return layout("Admin", f'<section class="panel login"><h1>Admin</h1>{message}{form}</section>')


def order_cards(orders, csrf):
    token = f'<input type="hidden" name="csrf" value="{csrf}">'
    cards = []
    for order in orders:
        label, transitions = STATUS[order["status"]]
        lines = "".join(f'<li>{item["quantity"]} × <span>{escape(item["name"])}</span>'
                        + "".join(f'<small class="order-option">{escape(option)}</small>' for option in item.get("options", []))
                        + "</li>" for item in json.loads(order["items"]))
        actions = "".join(f'<button class="secondary" name="status" value="{key}">{value}</button>'
                          for key, value in transitions.items()
                          if key != "cancelled" or order["payment"] != "online" or not order["paid"])
        payment = {"card": "Card at pickup", "cash": "Cash at pickup",
                   "online": "Paid online", "demo": "Card demo · No charge", "qr": "QR demo · No charge"}[order["payment"]]
        note = f'<p class="order-note" data-user-content>{escape(order["note"])}</p>' if order["note"] else ""
        pickup = f'<p><strong>Pickup {operations.display_at(datetime.fromisoformat(order["pickup_at"]))}</strong></p>' if order["pickup_at"] else ""
        cards.append(f'''<article class="panel order" data-ref="{order["reference"]}"><header><h3>#{order["reference"]}</h3>
          <span class="pill">{label}</span></header>
          <p><span data-user-content>{escape(order["name"])} · {escape(order["phone"])}</span><br>
          <small>{order["created"][:16]} UTC</small></p>{pickup}<ul>{lines}</ul>{note}
          <p><strong>{money(order["total"])}</strong> · {payment}</p>
          <form method="post" action="/admin/status">{token}
          <input type="hidden" name="order" value="{order["id"]}">{actions}</form></article>''')
    return "".join(cards) or "<p>There are no orders yet.</p>"


def kitchen_orders(db):
    return db.execute("""SELECT * FROM orders WHERE payment NOT IN ('online', 'demo', 'qr') OR paid = 1
        ORDER BY CASE WHEN status IN ('completed', 'cancelled') THEN 1 ELSE 0 END, id DESC""").fetchall()


def staff_page(orders, unavailable, csrf, config, error=""):
    token = f'<input type="hidden" name="csrf" value="{csrf}">'
    menu = "".join(f'<li><span>{escape(item["name"])}</span><form method="post" action="/admin/menu">{token}'
                   f'<input type="hidden" name="item" value="{key}"><button class="secondary" name="available"'
                   f' value="{1 if key in unavailable else 0}">'
                   f'{"Make available" if key in unavailable else "Mark sold out"}</button></form></li>'
                   for key, item in MENU.items())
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
    message = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    return layout("Admin", f'''<div class="staff-heading"><h1>Admin</h1>
      <form method="post" action="/admin/logout">{token}<button class="secondary">Log out</button></form></div>
      <div class="staff-heading"><h2>Orders</h2><form method="post" action="/admin/pause">{token}
      <button name="paused" value="{0 if config["paused"] else 1}">{pause}</button></form></div>
      <p class="field-help"><strong>{queue_status}</strong> · <span id="queue-status" role="status">Updates automatically every 4 seconds.</span></p>
      <div class="order-grid" id="order-grid">{order_cards(orders, csrf)}</div>
      <section class="panel availability"><h2>Opening hours and pickup</h2><p>Vietnam local time</p>{message}
      <form method="post" action="/admin/hours">{token}
      <label>Preparation time (minutes)<input name="lead" type="number" min="5" max="180" value="{config["lead"]}" required></label>
      <div class="hours-editor">{"".join(days)}</div><button>Save opening hours</button></form></section>
      <script src="/admin.js" defer></script>
      <section class="panel availability"><h2>Availability</h2><ul>{menu}</ul></section>''')


def payment_receipt(row, demo=False):
    notice = "Demo confirmed. No money was transferred." if demo else "We received your payment."
    pickup = f'<p><strong>Pickup {operations.display_at(datetime.fromisoformat(row["pickup_at"]))}</strong></p>' if row["pickup_at"] else ""
    return layout("Order confirmation", f'''<section class="panel login payment-panel">
      <h1>Thanks for your order</h1><p>{notice}</p>
      <p><span>Order number</span> <strong>#{row["reference"]}</strong> · {money(row["total"])}</p>{pickup}
      <p><a href="/?bestilt=1">Back to menu</a></p></section>''')


def demo_page(order):
    title = "QR payment demo" if order["payment"] == "qr" else "Online card demo"
    pixels = ""
    if order["payment"] == "qr":
        # Decorative blocks only. They intentionally lack encoded payment information.
        digest = sha256(order["reference"].encode()).digest()
        modules = []
        for y in range(21):
            for x in range(21):
                corner = next(((x - left, y - top) for left, top in ((0, 0), (14, 0), (0, 14))
                               if left <= x < left + 7 and top <= y < top + 7), None)
                if corner:
                    dx, dy = corner
                    active = dx in (0, 6) or dy in (0, 6) or (2 <= dx <= 4 and 2 <= dy <= 4)
                else:
                    active = bool(digest[(y * 21 + x) % 32] & (1 << ((x + y) % 8)))
                modules.append('<i class="filled"></i>' if active else '<i></i>')
        pixels = '<div class="fake-qr" aria-hidden="true">' + "".join(modules) + "</div>"
    return layout(title, f'''<section class="panel login payment-panel"><span class="pill">Demo only</span>
      <h1>{title}</h1><p>This is a simulation. No money will be transferred.</p>
      {pixels}<p><span>Order total</span> <strong>{money(order["total"])}</strong></p>
      <form method="post" action="/demo-payment">
        <input type="hidden" name="order" value="{escape(order["request_id"], quote=True)}">
        <button>Simulate payment</button>
      </form><p><a href="/?betaling=afbrudt#bestilling">Return to the cart</a></p></section>''')


class RestaurantServer(ThreadingHTTPServer):
    def __init__(self, address, db_path, secure_cookie, demo_payments=False):
        super().__init__(address, Handler)
        self.db_path = db_path
        self.secure_cookie = secure_cookie
        self.stripe = payments.configuration()
        self.demo_payments = demo_payments
        self.attempts = defaultdict(deque)
        self.lock = threading.Lock()

    def allow_login(self, address):
        now = time.monotonic()
        with self.lock:
            for key, attempts in list(self.attempts.items()):
                while attempts and now - attempts[0] > 300:
                    attempts.popleft()
                if not attempts:
                    del self.attempts[key]
            attempts = self.attempts[address]
            if len(attempts) >= 8:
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
        self.log_message("%s %s %s", self.command, urlsplit(self.path).path, code)

    def reply(self, status, content, mime="text/html; charset=utf-8", headers=None):
        if mime.startswith("text/html") and content:
            source = content.decode() if isinstance(content, bytes) else content
            content = localization.html(source, self.language())
        body = content.encode() if isinstance(content, str) else content
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        explicit = parse_qs(urlsplit(self.path).query).get("lang", [""])[0]
        if explicit in localization.LANGUAGES:
            self.send_header("Set-Cookie", f"restaurant_language={explicit}; Path=/; SameSite=Lax; Max-Age=31536000")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, data):
        if isinstance(data, dict):
            for key in ("error", "message"):
                if key in data:
                    data[key] = localization.translate(data[key], self.language())
        self.reply(status, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    def redirect(self, path, cookie=None):
        headers = {"Location": path}
        if cookie:
            headers["Set-Cookie"] = cookie
        self.reply(HTTPStatus.SEE_OTHER, "", headers=headers)

    def cookie(self, token="", lifetime=0):
        secure = "; Secure" if self.server.secure_cookie else ""
        return f"restaurant_admin={token}; Path=/admin; HttpOnly; SameSite=Lax; Max-Age={lifetime}{secure}"

    def session(self, db):
        try:
            value = SimpleCookie(self.headers.get("Cookie", "")).get("restaurant_admin")
        except CookieError:
            return None
        if not value or len(value.value) > 128:
            return None
        return db.execute("SELECT * FROM sessions WHERE token = ? AND expires > ?",
                          (sha256(value.value.encode()).hexdigest(), int(time.time()))).fetchone()

    def do_GET(self):
        path = urlsplit(self.path).path
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/admin.js": ("admin.js", "text/javascript; charset=utf-8"),
            "/hero.webp": ("hero.webp", "image/webp"),
            "/menu-photos.webp": ("menu-photos.webp", "image/webp"),
            "/seasonal-photos.webp": ("seasonal-photos.webp", "image/webp"),
        }
        if path in assets:
            name, mime = assets[path]
            asset = ROOT / name
            if asset.is_file():
                self.reply(200, asset.read_bytes(), mime)
                return
        with database(self.server.db_path) as db:
            if path == "/api/order-window":
                self.json(200, operations.order_window(operations.settings(db)))
                return
            if path == "/api/order-receipt":
                reference = self.headers.get("X-Order-Request", "")
                row = db.execute("""SELECT reference, total, pickup_at FROM orders
                    WHERE request_id = ? AND (payment NOT IN ('online', 'demo', 'qr') OR paid = 1)""", (reference,)).fetchone()
                self.json(200 if row else 404, dict(row) if row else {})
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
            if path == "/api/payment-options":
                self.json(200, {"online": bool(self.server.stripe), "demo": self.server.demo_payments})
                return
            if path == "/demo-payment" and self.server.demo_payments:
                request_id = parse_qs(urlsplit(self.path).query).get("order", [""])[0]
                row = db.execute("SELECT * FROM orders WHERE request_id = ? AND payment IN ('demo', 'qr')",
                                 (request_id,)).fetchone()
                if not row:
                    self.reply(404, layout("Page not found", "<h1>Page not found</h1>"))
                else:
                    self.reply(200, payment_receipt(row, demo=True) if row["paid"] else demo_page(row))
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
                    db.commit()
                    self.reply(200, payment_receipt(row))
                else:
                    self.reply(400, layout("Payment", "<h1>Payment is unconfirmed</h1><p>Reload this page if you just paid.</p>"))
                return
            if path == "/api/menu":
                unavailable = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
                language = self.language()
                output = []
                for key, item in MENU.items():
                    groups = []
                    for group in menu_options.groups(key):
                        choices = [dict(option, label=localization.translate(option["label"], language),
                                        available=option["component"] not in unavailable) for option in group["choices"]]
                        groups.append(dict(label=localization.translate(group["label"], language), choices=choices))
                    available = key not in unavailable and all(any(choice["available"] for choice in group["choices"]) for group in groups)
                    output.append(dict(item, available=available, groups=groups,
                                       category=localization.translate(item["category"], language),
                                       name=localization.translate(item["name"], language),
                                       description=localization.translate(item["description"], language)))
                self.json(200, output)
                return
            if path in ("/admin", "/admin/login"):
                session = self.session(db)
                if session:
                    if path == "/admin/login":
                        self.redirect("/admin")
                        return
                    orders = kitchen_orders(db)
                    unavailable = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
                    self.reply(200, staff_page(orders, unavailable, session["csrf"], operations.settings(db)))
                    return
                if path == "/admin":
                    self.redirect("/admin/login")
                    return
                exists = db.execute("SELECT 1 FROM admin").fetchone()
                self.reply(200, login_page(exists))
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
            if not 0 < size <= 20000:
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
                        payments.record_payment(db, event["data"]["object"])
            except (KeyError, ValueError, TypeError):
                self.json(400, {"error": "Webhook rejected."})
                return
            self.json(200, {"received": True})
            return
        if path == "/api/orders" and self.headers.get_content_type() == "application/json":
            try:
                self.order(json.loads(raw))
            except (ValueError, TypeError):
                self.json(400, {"error": "Check your contact details and cart."})
            return
        if path == "/demo-payment" and self.server.demo_payments and self.headers.get_content_type() == "application/x-www-form-urlencoded":
            try:
                request_id = parse_qs(raw, max_num_fields=1).get("order", [""])[0]
            except ValueError:
                self.json(400, {"error": "Invalid form."})
                return
            with database(self.server.db_path) as db:
                row = db.execute("SELECT * FROM orders WHERE request_id = ? AND payment IN ('demo', 'qr')",
                                 (request_id,)).fetchone()
                if not row:
                    self.json(404, {"error": "Page not found."})
                    return
                db.execute("UPDATE orders SET paid = 1 WHERE id = ?", (row["id"],))
            self.redirect(f"/demo-payment?order={request_id}")
            return
        if path not in {"/admin/login", "/admin/logout", "/admin/menu", "/admin/status", "/admin/pause", "/admin/hours"}:
            self.json(404, {"error": "Page not found."})
            return
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.json(415, {"error": "Invalid form."})
            return
        try:
            form = {key: values[0] for key, values in parse_qs(raw, max_num_fields=24).items()}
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
            db.execute("BEGIN IMMEDIATE")
            if path == "/admin/status":
                row = db.execute("""SELECT status, paid, payment FROM orders WHERE id = ?
                                 AND (payment NOT IN ('online', 'demo', 'qr') OR paid = 1)""",
                                 (form.get("order"),)).fetchone()
                status = form.get("status")
                if not row or status not in STATUS[row["status"]][1] or (
                        status == "cancelled" and row["payment"] == "online" and row["paid"]):
                    self.json(409, {"error": "The order status has changed. Reload the admin page."})
                    return
                db.execute("UPDATE orders SET status = ? WHERE id = ?", (status, form["order"]))
            elif path == "/admin/pause":
                if form.get("paused") not in {"0", "1"}:
                    self.json(400, {"error": "Invalid ordering status."})
                    return
                db.execute("UPDATE shop_settings SET paused = ? WHERE id = 1", (int(form["paused"]),))
            elif path == "/admin/hours":
                try:
                    operations.update_hours(db, form)
                except ValueError as error:
                    unavailable = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
                    self.reply(400, staff_page(kitchen_orders(db), unavailable, session["csrf"],
                                               operations.settings(db), str(error)))
                    return
            else:
                item, available = form.get("item"), form.get("available")
                if item not in MENU or available not in {"0", "1"}:
                    self.json(400, {"error": "Invalid menu item."})
                    return
                if available == "1":
                    db.execute("DELETE FROM sold_out WHERE item_id = ?", (item,))
                else:
                    db.execute("INSERT OR IGNORE INTO sold_out VALUES (?)", (item,))
            db.commit()
            self.redirect("/admin")

    def login(self, db, form):
        admin = db.execute("SELECT * FROM admin").fetchone()
        if not self.server.allow_login(self.client_address[0]):
            self.reply(429, login_page(admin, "Too many attempts. Try again shortly."))
            return
        password = form.get("password", "")
        if not admin or not 1 <= len(password) <= 256 or form.get("username") != "admin" or not secrets.compare_digest(
                admin["digest"], password_digest(password, admin["salt"])):
            self.reply(401, login_page(admin, "Incorrect username or password."))
            return
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires <= ?", (int(time.time()),))
        db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (
            sha256(token.encode()).hexdigest(), secrets.token_urlsafe(24), int(time.time()) + SESSION_SECONDS))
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
        items = []
        for item_id, count in quantities.items():
            if not 1 <= len(item_id) <= 80 or type(count) is not int or not 1 <= count <= 20:
                raise ValueError
            items.append(menu_options.resolve(MENU, item_id, count))
        total = sum(item["price"] * item["quantity"] for item in items)
        digest = request_hash(name, phone, note, payment, quantities)
        with database(self.server.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM orders WHERE request_id = ?",
                                  (request_id,)).fetchone()
            if existing:
                previous = existing["request_hash"] or request_hash(
                    existing["name"], existing["phone"], existing["note"], existing["payment"],
                    {item["id"]: item["quantity"] for item in json.loads(existing["items"])})
                if previous != digest:
                    self.json(409, {"error": "This request already belongs to a different order."})
                    return
                reference, total, payment = existing["reference"], existing["total"], existing["payment"]
                items = json.loads(existing["items"])
                pickup = existing["pickup_at"]
            else:
                window = operations.order_window(operations.settings(db))
                if not window["available"]:
                    self.json(409, {"error": window["message"]})
                    return
                pickup = window["pickup_at"]
                unavailable = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
                if any(unavailable.intersection(item["components"]) for item in items):
                    self.json(409, {"error": "An item sold out. Review your updated cart."})
                    return
                reference = secrets.token_hex(5).upper()
                db.execute("""INSERT INTO orders
                    (reference, request_id, name, phone, note, items, total, payment, request_hash, pickup_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (reference, request_id, name, phone, note, json.dumps(items, ensure_ascii=False), total,
                     payment, digest, pickup))
            db.commit()
        result = {"reference": reference, "total": total, "pickup_at": pickup}
        if payment in DEMO_METHODS and not (existing and existing["paid"]):
            result["checkout"] = "/demo-payment?order=" + request_id
        if payment == "online" and not (existing and existing["paid"]):
            if not self.server.stripe:
                self.json(503, {"error": "Online payment is temporarily unavailable."})
                return
            try:
                result["checkout"] = payments.start_checkout(reference, items, self.server.stripe)
            except (URLError, TimeoutError, ValueError, KeyError):
                self.json(502, {"error": "Could not open checkout. Try again or pay at pickup."})
                return
        self.json(200 if existing else 201, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8030)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--db", type=Path, default=ROOT / "restaurant.sqlite3")
    parser.add_argument("--set-admin", action="store_true")
    parser.add_argument("--secure-cookie", action="store_true", help="Use behind HTTPS.")
    parser.add_argument("--demo-payments", action="store_true", help="Enable simulated card and QR checkout on loopback only.")
    args = parser.parse_args()
    if args.demo_payments and args.host not in {"127.0.0.1", "localhost"}:
        parser.error("Demo payments are limited to the local preview.")
    initialize(args.db)
    if args.set_admin:
        password = getpass("New admin password (at least 12 characters): ")
        if not 12 <= len(password) <= 256 or password != getpass("Repeat the password: "):
            parser.error("Passwords must match and have 12 to 256 characters.")
        set_password(args.db, password)
        print("The admin password was saved.")
        return
    with RestaurantServer((args.host, args.port), args.db, args.secure_cookie, args.demo_payments) as server:
        print(f"Ovn & Bord is running at http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    if st is not None and st.runtime.exists():
        st.title("Ovn & Bord")
        st.write("Start the ordering server with `python app.py`, then open the restaurant website.")
        st.link_button("Open local restaurant website", "http://127.0.0.1:8030/")
    else:
        main()
