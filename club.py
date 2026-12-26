"""Customer accounts and the rewards that belong to them.

A reward is tied to an account, so there is no code to share or guess. It is
available until an order reserves it and used once that order is picked up.

Streamlit Cloud drops cookies and the app's own headers, so the browser keeps the
session token itself and sends it in the body of its requests. Only its hash is stored.
"""

from hashlib import sha256
from html import escape
import json
import re
import secrets
import time

import birthday
import customer_memory
import newsletter
import operations
import points
import wheel


SESSION_SECONDS = 7 * 24 * 3600
INACTIVE_SECONDS = 90 * 24 * 3600
# Outside the demo, an account nobody has used for two years is deleted.
ACCOUNT_RETENTION_SECONDS = 2 * 365 * 24 * 3600
CONFIRM_SECONDS = 24 * 3600
# What a new account gets while the wheel is off, in percent. The limits are set in admin.
WELCOME = 10
# Rewards that only count on a customer's first order, and what orders and receipts call each reward.
FIRST_ORDER = ("welcome", "wheel")
LABELS = {"welcome": "Welcome discount", "wheel": "Wheel prize", "points": "Points discount", "birthday": "Birthday gift"}
# An order that is cancelled, or whose demo payment ran out, does not count.
COUNTED = "o.status <> 'cancelled' AND (o.payment NOT IN ('demo', 'qr') OR o.paid = 1 OR o.created >= ?)"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
# A shared customer for trying the club. The club page shows the login.
TEST_NAME = "Test Customer"
TEST_EMAIL = "kunde@nordicnapels.vn"
TEST_PASSWORD = "kunde123"
TEST_LOGIN_NOTE = "This login is shared. Do not enter personal details."
EMAIL = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+")


def initialize(db):
    # email is the address as entered; email_key is the form that must be unique.
    # A used reward outlives a deleted account, so its phone number cannot claim another welcome reward.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY, email TEXT NOT NULL, email_key TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, phone TEXT, salt BLOB NOT NULL, digest BLOB NOT NULL,
            language TEXT NOT NULL DEFAULT 'en', verified_at TEXT,
            birth_month INTEGER CHECK (birth_month BETWEEN 1 AND 12),
            birth_day INTEGER CHECK (birth_day BETWEEN 1 AND 31),
            last_seen INTEGER NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS customer_sessions (
            token TEXT PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS customer_sessions_by_customer ON customer_sessions(customer_id);
        CREATE TABLE IF NOT EXISTS rewards (
            id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
            source TEXT NOT NULL CHECK (source IN ('welcome', 'wheel', 'points', 'birthday')),
            kind TEXT NOT NULL CHECK (kind IN ('percent', 'amount', 'item')),
            value INTEGER NOT NULL CHECK (value > 0 AND (kind <> 'percent' OR value <= 100)),
            item_id TEXT, minimum INTEGER NOT NULL DEFAULT 0 CHECK (minimum >= 0),
            maximum INTEGER CHECK (maximum > 0), expires INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'reserved', 'used')),
            order_ref TEXT REFERENCES orders(reference) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
            phone_key TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS rewards_by_order ON rewards(order_ref);
        CREATE INDEX IF NOT EXISTS rewards_by_customer ON rewards(customer_id);
        CREATE UNIQUE INDEX IF NOT EXISTS one_first_order_reward_per_customer ON rewards(customer_id)
            WHERE source IN ('welcome', 'wheel');
        CREATE UNIQUE INDEX IF NOT EXISTS one_first_order_reward_per_phone ON rewards(phone_key)
            WHERE source IN ('welcome', 'wheel') AND status IN ('reserved', 'used');
        CREATE TABLE IF NOT EXISTS demo_mail (
            id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            token TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS demo_mail_by_customer ON demo_mail(customer_id);
    """)
    wheel.initialize(db)
    newsletter.initialize(db)
    points.initialize(db)
    columns = db.columns("customers")
    for column, definition in (
        ("points", "INTEGER NOT NULL DEFAULT 0 CHECK (points >= 0)"),
        ("birthday_set", "INTEGER"),
        ("birthday_gift", "INTEGER"),
    ):
        if column not in columns:
            db.execute(f"ALTER TABLE customers ADD COLUMN {column} {definition}")
    columns = db.columns("orders")
    for column, definition in (
        ("customer_id", "INTEGER REFERENCES customers(id) ON DELETE SET NULL"),
        ("reward_id", "INTEGER REFERENCES rewards(id) ON DELETE SET NULL"),
        ("discount_amount", "INTEGER NOT NULL DEFAULT 0 CHECK (discount_amount >= 0)"),
        ("discount_label", "TEXT NOT NULL DEFAULT ''"),
    ):
        if column not in columns:
            db.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")
    db.execute("CREATE INDEX IF NOT EXISTS orders_by_customer ON orders(customer_id)")


def email_key(value):
    """Return the form of an address that must be unique, or "" when it is not an address."""
    email = value.strip().casefold() if isinstance(value, str) else ""
    if len(email) > 254 or not EMAIL.fullmatch(email):
        return ""
    # guest+pizza@example.com reaches the same inbox as guest@example.com.
    name, domain = email.rsplit("@", 1)
    name = name.split("+", 1)[0]
    return f"{name}@{domain}" if name else ""


def account_details(form):
    """Check a sign-up form and return (name, email, password)."""
    name, email, password = (form.get(field, "") for field in ("name", "email", "password"))
    if not all(isinstance(value, str) for value in (name, email, password)):
        raise ValueError("Check your account details.")
    name = " ".join(name.split())
    if not 1 <= len(name) <= 80:
        raise ValueError("Enter your name with up to 80 characters.")
    if not email_key(email):
        raise ValueError("Enter a valid email address.")
    if not 8 <= len(password) <= 256:
        raise ValueError("Choose a password with 8 to 256 characters.")
    return name, email.strip(), password


def sign_up(db, name, email, salt, digest, language):
    """Create the account and return the customer's id."""
    instant = int(time.time())
    row = db.execute("""INSERT INTO customers (email, email_key, name, salt, digest, language, last_seen)
                        VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (email_key) DO NOTHING RETURNING id""",
                     (email, email_key(email), name, salt, digest, language, instant)).fetchone()
    if not row:
        raise ValueError("An account with this email already exists. Sign in instead.")
    send_confirmation(db, row["id"])
    welcome(db, row["id"])
    return row["id"]


def add_test_customer(db, salt, digest):
    """Create the test customer with a confirmed email, so the wheel is ready to spin."""
    customer_id = sign_up(db, TEST_NAME, TEST_EMAIL, salt, digest, "en")
    db.execute("DELETE FROM demo_mail WHERE customer_id = ?", (customer_id,))
    db.execute("UPDATE customers SET verified_at = CURRENT_TIMESTAMP WHERE id = ?", (customer_id,))


def first_reward(db, customer_id):
    return db.execute("SELECT 1 FROM rewards WHERE customer_id = ? AND source IN ('welcome', 'wheel')",
                      (customer_id,)).fetchone() is not None


def add_reward(db, customer_id, source, kind, value, item_id=None, expires=None):
    """Save a reward with today's limits. The highest discount is for percentages; a free dish has its own price."""
    limits = wheel.settings(db)
    row = db.execute("""INSERT INTO rewards (customer_id, source, kind, value, item_id, minimum, maximum, expires)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING id""",
                     (customer_id, source, kind, value, item_id, limits["minimum"],
                      limits["maximum"] if kind == "percent" else None,
                      expires or int(time.time()) + limits["days"] * 24 * 3600)).fetchone()
    return row["id"] if row else None


def welcome(db, customer_id):
    """While the wheel is off, a customer without a first reward gets the fixed discount."""
    if not wheel.on_offer(db) and not first_reward(db, customer_id) and not has_ordered(db, customer_id):
        add_reward(db, customer_id, "welcome", "percent", WELCOME)


def exchange(db, customer, seen):
    """Buy a discount with points. seen is the balance the customer saw, so a double click buys one."""
    if seen != customer["points"]:
        raise ValueError("Your points changed. Reload the page.")
    if not points.add(db, customer["id"], "exchange:" + secrets.token_hex(16), "exchange", -points.COST):
        raise ValueError("You do not have enough points yet.")
    add_reward(db, customer["id"], "points", "amount", points.VALUE)


def birthday_gift(db, customer):
    gift = birthday.due(db, customer)
    if gift:
        add_reward(db, customer["id"], "birthday", "item", 1, *gift)


def send_confirmation(db, customer_id):
    """Put a confirmation link in the simulated outbox, which only the customer sees. No email is sent.

    The outbox has to show the link, so it is stored as written. With real email, store only its hash.
    """
    db.execute("DELETE FROM demo_mail WHERE customer_id = ?", (customer_id,))
    db.execute("INSERT INTO demo_mail (customer_id, token, expires) VALUES (?, ?, ?)",
               (customer_id, secrets.token_urlsafe(32), int(time.time()) + CONFIRM_SECONDS))


def confirm(db, token):
    """Confirm the address behind a link. The link works once."""
    row = db.execute("DELETE FROM demo_mail WHERE token = ? AND expires > ? RETURNING customer_id",
                     (token if isinstance(token, str) else "", int(time.time()))).fetchone()
    if not row:
        raise ValueError("This link has expired or was already used.")
    db.execute("UPDATE customers SET verified_at = CURRENT_TIMESTAMP WHERE id = ?", (row["customer_id"],))


def wheel_state(db, customer):
    """Return "spin", "confirm" when the email must be confirmed first, or None."""
    if not wheel.on_offer(db) or first_reward(db, customer["id"]) or has_ordered(db, customer["id"]):
        return None
    return "spin" if customer["verified_at"] else "confirm"


def spin(db, customer):
    """Pick the customer's prize and return its id. Asking again returns the same prize."""
    earlier = db.execute("SELECT prize_id FROM wheel_spins WHERE customer_id = ?", (customer["id"],)).fetchone()
    if earlier:
        return earlier["prize_id"]
    state = wheel_state(db, customer)
    if state != "spin":
        raise ValueError("Confirm your email before you spin the wheel." if state else "You cannot spin the wheel right now.")
    email = customer_memory.digest("spin:" + customer["email_key"])
    # The same address may have spun on an account that was deleted since.
    earlier = db.execute("SELECT prize_id FROM wheel_spins WHERE email_hash = ?", (email,)).fetchone()
    prizes = wheel.every_prize(db)
    prize = next((entry for entry in prizes if earlier and entry["id"] == earlier["prize_id"]), None) or wheel.pick(wheel.on_offer(db))
    reward = add_reward(db, customer["id"], "wheel", prize["kind"], prize["value"], prize["item_id"])
    db.execute("""INSERT INTO wheel_spins (customer_id, email_hash, prize_id, reward_id, created) VALUES (?, ?, ?, ?, ?)
                  ON CONFLICT (email_hash) DO UPDATE SET customer_id = excluded.customer_id, reward_id = excluded.reward_id""",
               (customer["id"], email, prize["id"], reward, int(time.time())))
    return prize["id"]


def by_email(db, email):
    return db.execute("SELECT * FROM customers WHERE email_key = ?", (email_key(email),)).fetchone()


def session_key(token):
    return sha256(token.encode()).hexdigest() if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else ""


def start_session(db, customer_id):
    instant = int(time.time())
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM customer_sessions WHERE expires <= ?", (instant,))
    db.execute("INSERT INTO customer_sessions (token, customer_id, expires) VALUES (?, ?, ?)",
               (session_key(token), customer_id, instant + SESSION_SECONDS))
    db.execute("UPDATE customers SET last_seen = ? WHERE id = ?", (instant, customer_id))
    return token


def end_session(db, token):
    db.execute("DELETE FROM customer_sessions WHERE token = ?", (session_key(token),))


def signed_in(db, token):
    key = session_key(token)
    return db.execute("""SELECT c.* FROM customer_sessions s JOIN customers c ON c.id = s.customer_id
                         WHERE s.token = ? AND s.expires > ?""", (key, int(time.time()))).fetchone() if key else None


def account(db, customer):
    """Describe the signed-in customer for the browser."""
    release_unpaid(db)
    welcome(db, customer["id"])
    birthday_gift(db, customer)
    # A reward on an unfinished demo payment is still shown, so the guest can go back and finish the same order.
    rows = db.execute("""SELECT r.* FROM rewards r LEFT JOIN orders o ON o.reference = r.order_ref
                         WHERE r.customer_id = ? AND ((r.status = 'available' AND r.expires > ?)
                             OR (r.status = 'reserved' AND o.payment IN ('demo', 'qr') AND o.paid = 0
                                 AND o.status <> 'cancelled'))
                         ORDER BY r.expires, r.id""", (customer["id"], int(time.time()))).fetchall()
    fields = ("id", "source", "kind", "value", "item_id", "minimum", "maximum", "expires")
    rewards = [{field: row[field] for field in fields} | {"reserved": row["status"] == "reserved"} for row in rows
               if row["source"] not in FIRST_ORDER or not has_ordered(db, customer["id"], row["order_ref"])]
    state = wheel_state(db, customer)
    subscribed = newsletter.subscribed(db, customer["id"])
    unconfirmed = not customer["verified_at"] and (state == "confirm" or subscribed)
    mail = db.execute("SELECT token FROM demo_mail WHERE customer_id = ? AND expires > ?",
                      (customer["id"], int(time.time()))).fetchone() if unconfirmed else None
    return {"signed_in": True, "name": customer["name"], "email": customer["email"],
            "phone": customer["phone"] or "", "rewards": rewards, "wheel": state,
            "confirm": unconfirmed, "newsletter": subscribed, "inbox": newsletter.inbox(db, customer["id"]),
            "confirm_link": f"/club?confirm={mail['token']}" if mail else None,
            "points": points_view(db, customer), "orders": past_orders(db, customer["id"]),
            "birthday": {"month": customer["birth_month"], "day": customer["birth_day"]}}


def points_view(db, customer):
    limits = wheel.settings(db)
    return {"balance": customer["points"], "worth": points.WORTH, "cost": points.COST, "value": points.VALUE,
            "minimum": limits["minimum"], "days": limits["days"], "history": points.history(db, customer["id"])}


def past_orders(db, customer_id):
    """The latest orders, with the cart lines needed to order the same again."""
    rows = db.execute(f"""SELECT o.reference, o.created, o.total, o.items FROM orders o WHERE o.customer_id = ? AND {COUNTED}
                          ORDER BY o.id DESC LIMIT 5""", (customer_id, operations.demo_payment_cutoff()))
    return [{"reference": row["reference"], "date": row["created"][:10], "total": row["total"],
             "items": [{key: item[key] for key in ("id", "dish_id", "name", "quantity")} for item in json.loads(row["items"])]}
            for row in rows]


def has_ordered(db, customer_id, besides=None):
    return db.execute(f"SELECT 1 FROM orders o WHERE o.customer_id = ? AND o.reference <> ? AND {COUNTED} LIMIT 1",
                      (customer_id, besides or "", operations.demo_payment_cutoff())).fetchone() is not None


def phone_has_ordered(db, phone):
    number = customer_memory.normalized_phone(phone)
    rows = db.execute(f"SELECT DISTINCT o.phone FROM orders o WHERE o.phone <> '' AND {COUNTED}",
                      (operations.demo_payment_cutoff(),))
    return any(customer_memory.normalized_phone(row["phone"]) == number for row in rows)


def discount(reward, items):
    """Return what the reward takes off the food. The delivery fee is never reduced."""
    total = sum(item["price"] * item["quantity"] for item in items)
    if total < reward["minimum"]:
        return 0
    if reward["kind"] == "item":
        # One free dish: the cheapest one in the cart, when it is there with different options.
        return min((item["price"] for item in items if item["dish_id"] == reward["item_id"]), default=0)
    amount = total * reward["value"] // 100 if reward["kind"] == "percent" else reward["value"]
    return min(amount, reward["maximum"] or amount, total)


def usable(db, customer, reward_id, phone):
    """Return the customer's reward for a new order, or raise ValueError with a message for the guest."""
    if not customer:
        raise ValueError("Sign in again to use your discount.")
    release_unpaid(db)
    reward = db.execute("""SELECT * FROM rewards WHERE id = ? AND customer_id = ? AND status = 'available'
                           AND expires > ?""", (reward_id, customer["id"], int(time.time()))).fetchone()
    if not reward:
        raise ValueError("This discount is no longer available. Review your order again.")
    if reward["source"] in FIRST_ORDER and (
            has_ordered(db, customer["id"]) or phone_has_ordered(db, phone) or db.execute(
                """SELECT 1 FROM rewards WHERE phone_key = ? AND source IN ('welcome', 'wheel')
                   AND status IN ('reserved', 'used')""", (reward_phone_key(phone),)).fetchone()):
        raise ValueError("The welcome discount is for first orders only. Turn it off to continue.")
    if reward["source"] == "birthday" and db.execute(
            """SELECT 1 FROM rewards WHERE phone_key = ? AND source = 'birthday' AND status IN ('reserved', 'used')
               AND expires > ?""", (reward_phone_key(phone), int(time.time()) - birthday.GIFT_SECONDS)).fetchone():
        raise ValueError("This phone number has already had a birthday gift this year. Turn it off to continue.")
    return reward


def reward_phone_key(phone):
    return customer_memory.digest("reward:" + customer_memory.normalized_phone(phone))


def reserve(db, reward, phone, reference):
    db.execute("UPDATE rewards SET status = 'reserved', order_ref = ?, phone_key = ? WHERE id = ?",
               (reference, reward_phone_key(phone), reward["id"]))


def release(db, reference):
    """Give a reward back when its order is cancelled, with at least a day left to use it."""
    db.execute("DELETE FROM rewards WHERE order_ref = ? AND status = 'reserved' AND customer_id IS NULL", (reference,))
    tomorrow = int(time.time()) + 24 * 3600
    db.execute("""UPDATE rewards SET status = 'available', order_ref = NULL, phone_key = NULL,
                  expires = CASE WHEN expires < ? THEN ? ELSE expires END
                  WHERE order_ref = ? AND status = 'reserved'""", (tomorrow, tomorrow, reference))


def release_unpaid(db):
    """Give rewards back from demo payments that were never finished."""
    for row in db.execute("""SELECT o.reference FROM rewards r JOIN orders o ON o.reference = r.order_ref
                             WHERE r.status = 'reserved' AND o.payment IN ('demo', 'qr') AND o.paid = 0
                             AND o.created < ?""", (operations.demo_payment_cutoff(),)).fetchall():
        release(db, row["reference"])


def spend(db, reference):
    """The order was picked up, so its reward is gone for good."""
    db.execute("UPDATE rewards SET status = 'used' WHERE order_ref = ? AND status = 'reserved'", (reference,))


def remember_order(db, customer_id, phone):
    # The test customer is shared, so the next person must not see this phone number.
    db.execute("UPDATE customers SET phone = CASE WHEN email_key = ? THEN NULL ELSE ? END, last_seen = ? WHERE id = ?",
               (TEST_EMAIL, phone, int(time.time()), customer_id))


def money(amount):
    return f"{amount:,} VND".replace(",", ".")


# The top bar's way in to the club. account.js shows the customer's name when they are signed in.
ACCOUNT_LINK = """<a class="account-link" id="account-link" href="/club#signin-title">
        <span class="account-icon" aria-hidden="true"><svg viewBox="0 0 24 24"><circle cx="12" cy="8.2" r="3.9"/><path d="M4.4 20.4c.7-4 3.7-6.2 7.6-6.2s6.9 2.2 7.6 6.2"/></svg><span class="account-initial" data-user-content></span></span>
        <span class="account-label">Sign in</span></a>"""


def terms(db):
    limits = wheel.settings(db)
    return (f"Valid for {limits['days']} days on orders of at least {money(limits['minimum'])} before delivery. "
            f"The discount is at most {money(limits['maximum'])}.")


def perks():
    """What members get after the first order, for the chatbot."""
    return (f"Members get 1 point for every {money(points.WORTH)} of food when an order is picked up, and {points.COST} points "
            f"can be exchanged for {money(points.VALUE)} off a later order. A member who has saved a birthday gets a free dessert "
            "around the day, once a year.")


def offer(prizes):
    """What the front page tells guests who are not signed in: title, text, button and cart link."""
    if prizes:
        return ("Spin the wheel and save on your first order", "Join the customer club for free. Every field wins a prize.",
                "Create account", "Create an account and win a discount on your first order")
    return ("Get 10% off your first order", "Join the customer club. It is free, and your discount is ready right away.",
            "Create account", "Create an account and get 10% off your first order")


def popup(db, prizes, language):
    """The front page's invitation to join. club-popup.js decides when to open it."""
    if not prizes:
        return ""
    return f"""<dialog id="club-popup" aria-labelledby="club-popup-title" data-prizes="{escape(wheel.for_browser(db, prizes, language), quote=True)}">
      <form method="dialog"><button class="secondary club-popup-close" aria-label="Close">×</button></form>
      <svg viewBox="-120 -120 240 240" role="img" aria-label="Wheel with prizes"></svg>
      <h2 id="club-popup-title">Become a member and spin the wheel</h2>
      <p>Win a discount or a free dish for your first order. Every field wins.</p>
      <a class="button primary" href="/club">Become a member</a>
      <form method="dialog"><button class="secondary">No thanks</button></form>
      <details><summary>See prizes and chances</summary><ul class="wheel-chances"></ul>
        <p class="field-help">{terms(db)}</p></details>
    </dialog>"""


def page(db, language, *, test_login=False):
    """The club page. club.js shows the forms or the account, depending on the session."""
    prizes = wheel.on_offer(db)
    lead = ("Create an account, spin the wheel and win a prize for your first order. Every field wins." if prizes
            else "Create an account and get 10% off your first order.")
    wheel_section = f"""<section id="club-wheel" class="club-wheel" data-prizes="{escape(wheel.for_browser(db, prizes, language), quote=True)}" aria-labelledby="wheel-title" hidden>
        <div class="wheel-frame"><svg id="wheel" viewBox="-120 -120 240 240" role="img" aria-label="Wheel with prizes"></svg></div>
        <div><h2 id="wheel-title">Spin the wheel</h2>
          <p id="wheel-text"></p>
          <button type="button" class="primary" id="wheel-spin" hidden>Spin the wheel</button>
          <p id="wheel-result" class="wheel-result" role="status" tabindex="-1"></p>
          <p class="error" id="wheel-error" role="alert" hidden></p>
          <details><summary>See prizes and chances</summary><ul id="wheel-chances" class="wheel-chances"></ul>
            <p class="field-help">{terms(db)}</p></details></div>
      </section>""" if prizes else ""
    test_box = f"""<aside class="panel test-login" aria-labelledby="test-login-title">
            <h2 id="test-login-title">Test login</h2>
            <dl><div><dt>Email</dt><dd><code>{TEST_EMAIL}</code></dd></div>
            <div><dt>Password</dt><dd><code>{TEST_PASSWORD}</code></dd></div></dl>
            <p>{TEST_LOGIN_NOTE}</p>
          </aside>""" if test_login else ""
    days = "".join(f"<option>{day}</option>" for day in range(1, 32))
    months = "".join(f'<option value="{number}">{name}</option>' for number, name in enumerate(MONTHS, 1))
    return f"""<div class="club" id="club">
      <h1>Customer club</h1>
      <noscript><p class="error">Enable JavaScript in your browser to use the customer club.</p></noscript>
      <p id="club-status" role="status" hidden></p>
      <div id="club-intro" hidden><p class="club-lead">{lead}</p>
        <p class="field-help">{terms(db)}</p>
        <p class="club-ways"><a class="button primary" href="#signup-title">Create account</a>
          <a class="button secondary" href="#signin-title">Sign in</a></p></div>
      <section id="club-mail" class="panel" aria-labelledby="mail-title" hidden>
        <h2 id="mail-title" tabindex="-1">Confirm your email</h2>
        <p id="mail-reason"></p>
        <p class="field-help">Your confirmation message is below.</p>
        <article class="mail-view" id="mail-view"><p><strong>Nordic Napels</strong></p>
          <p>Welcome to the customer club. Confirm your email with the button below. The link works once, within 24 hours.</p>
          <a class="button" id="confirm-link">Confirm my email</a></article>
        <p class="error" id="mail-error" role="alert" hidden></p>
        <button type="button" class="secondary" id="mail-resend">Send a new link</button>
      </section>
      {wheel_section}
      <section id="club-guest" hidden>
        <div class="login-layout">
          <section class="panel login" aria-labelledby="signup-title"><h2 id="signup-title" tabindex="-1">Create account</h2>
            <form id="club-signup" method="post">
              <p class="error" role="alert" hidden></p>
              <label>Name<input name="name" autocomplete="name" maxlength="80" required></label>
              <label>Email<input name="email" type="email" autocomplete="email" maxlength="254" required></label>
              <label>Password<input name="password" type="password" autocomplete="new-password" minlength="8" maxlength="256" required aria-describedby="password-help"></label>
              <p class="field-help" id="password-help">At least 8 characters. Choose one you do not use anywhere else.</p>
              <label class="consent"><input type="checkbox" name="newsletter" value="1"> <span>{newsletter.CONSENT}</span></label>
              <button>Create account</button>
              <p class="field-help">We save your name, email and orders on your account. You can delete the account at any time.</p>
              <p class="field-help"><a href="/privacy">Privacy</a></p>
            </form></section>
          <div class="signin-column"><section class="panel login" aria-labelledby="signin-title"><h2 id="signin-title" tabindex="-1">Sign in</h2>
            <form id="club-login" method="post">
              <p class="error" role="alert" hidden></p>
              <label>Email<input name="email" type="email" autocomplete="username" maxlength="254" required></label>
              <label>Password<input name="password" type="password" autocomplete="current-password" maxlength="256" required></label>
              <button class="secondary">Sign in</button>
            </form></section>{test_box}</div>
        </div>
      </section>
      <section id="club-account" class="panel login" aria-labelledby="account-title" hidden>
        <h2 id="account-title" tabindex="-1">My account</h2>
        <p><strong id="account-name"></strong><br><span id="account-email"></span></p>
        <div id="account-rewards"></div>
        <p id="account-no-reward" hidden>You have no discounts right now.</p>
        <div class="receipt-actions"><a class="button" href="/#menu">Order now</a>
          <button type="button" class="secondary" id="club-logout">Sign out</button></div>
        <p class="field-help">You stay signed in until you close this tab.</p>
        <section aria-labelledby="points-title"><h3 id="points-title">Points</h3>
          <p class="club-points"><strong id="points-balance"></strong> <progress id="points-progress" aria-labelledby="points-title"></progress></p>
          <p class="field-help" id="points-terms"></p>
          <p class="error" id="points-error" role="alert" hidden></p>
          <button type="button" id="points-exchange"></button>
          <details id="points-history" hidden><summary>Points history</summary><ul class="club-list"></ul></details></section>
        <section id="club-orders" aria-labelledby="orders-title" hidden><h3 id="orders-title">Your orders</h3>
          <ul class="club-list"></ul></section>
        <section aria-labelledby="birthday-title"><h3 id="birthday-title">Birthday</h3>
          <p id="birthday-help">Tell us your birthday and get a free dessert. It is on your account from 7 days before to 7 days after the day.</p>
          <form id="club-birthday" method="post"><div class="club-birthday">
            <label>Day<select name="day"><option value="">–</option>{days}</select></label>
            <label>Month<select name="month"><option value="">–</option>{months}</select></label></div>
            <p class="field-help">It is up to you. We save only the day and month, and you can change them once a year. Choose – in both to remove them.</p>
            <p class="error" role="alert" hidden></p>
            <button class="secondary">Save birthday</button></form></section>
        <section class="club-newsletter" aria-labelledby="newsletter-title"><h3 id="newsletter-title">Newsletter</h3>
          <p id="newsletter-state" role="status"></p>
          <p class="field-help" id="newsletter-terms">{newsletter.CONSENT}</p>
          <p class="error" id="newsletter-error" role="alert" hidden></p>
          <button type="button" class="secondary" id="newsletter-toggle"></button></section>
        <section id="club-inbox" aria-labelledby="inbox-title" hidden><h3 id="inbox-title">Inbox</h3>
          <div id="inbox-mails"></div></section>
        <h3>Your data</h3>
        <p class="error" id="data-error" role="alert" hidden></p>
        <button type="button" class="secondary" id="club-data">Download my data</button>
        <p class="field-help"><a href="/privacy">Privacy</a></p>
        <details><summary>Delete my account</summary>
          <form id="club-delete" method="post">
            <p>Your account and unused discounts are deleted. The restaurant keeps the orders you already placed.</p>
            <p class="field-help">If you have spun the wheel, we keep a coded form of your email for 90 days, so that each email gets one prize.</p>
            <p class="error" role="alert" hidden></p>
            <label>Password<input name="password" type="password" autocomplete="current-password" maxlength="256" required></label>
            <button class="secondary">Delete account</button>
          </form></details>
      </section>
    </div><script src="/wheel.js" defer></script><script src="/club.js" defer></script>"""


def delete_account(db, customer_id):
    """Remove the customer. Orders stay, and so do rewards already spent on them."""
    db.execute("DELETE FROM rewards WHERE customer_id = ? AND status = 'available'", (customer_id,))
    db.execute("DELETE FROM customers WHERE id = ?", (customer_id,))


def purge(db, *, inactive_accounts=False):
    """Remove expired sessions and unused accounts: after 90 days in the open demo, else after two years."""
    instant = int(time.time())
    db.execute("DELETE FROM customer_sessions WHERE expires <= ?", (instant,))
    db.execute("DELETE FROM demo_mail WHERE expires <= ?", (instant,))
    db.execute("DELETE FROM wheel_spins WHERE customer_id IS NULL AND created <= ?", (instant - INACTIVE_SECONDS,))
    unused = INACTIVE_SECONDS if inactive_accounts else ACCOUNT_RETENTION_SECONDS
    for row in db.execute("SELECT id FROM customers WHERE last_seen <= ?", (instant - unused,)).fetchall():
        delete_account(db, row["id"])
