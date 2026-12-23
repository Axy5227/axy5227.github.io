"""Customer accounts and the rewards that belong to them.

A reward is tied to an account, so there is no code to share or guess. It is
available until an order reserves it and used once that order is picked up.

Streamlit Cloud drops cookies, so the browser keeps the session token itself and
sends it in the X-Customer-Session header. Only its hash is stored.
"""

from hashlib import sha256
import re
import secrets
import time


SESSION_SECONDS = 7 * 24 * 3600
REWARD_SECONDS = 14 * 24 * 3600
INACTIVE_SECONDS = 90 * 24 * 3600
WELCOME = {"kind": "percent", "value": 10, "minimum": 150_000, "maximum": 100_000}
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
    """)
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
    """Create the account with its welcome reward and return the customer's id."""
    instant = int(time.time())
    row = db.execute("""INSERT INTO customers (email, email_key, name, salt, digest, language, last_seen)
                        VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (email_key) DO NOTHING RETURNING id""",
                     (email, email_key(email), name, salt, digest, language, instant)).fetchone()
    if not row:
        raise ValueError("An account with this email already exists. Sign in instead.")
    db.execute("""INSERT INTO rewards (customer_id, source, kind, value, minimum, maximum, expires)
                  VALUES (?, 'welcome', ?, ?, ?, ?, ?)""",
               (row["id"], *WELCOME.values(), instant + REWARD_SECONDS))
    return row["id"]


def by_email(db, email):
    return db.execute("SELECT * FROM customers WHERE email_key = ?", (email_key(email),)).fetchone()


def session_key(token):
    return sha256(token.encode()).hexdigest() if re.fullmatch(r"[A-Za-z0-9_-]{43}", token or "") else ""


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
    rewards = db.execute("""SELECT id, source, kind, value, item_id, minimum, maximum, expires FROM rewards
                            WHERE customer_id = ? AND status = 'available' AND expires > ? ORDER BY expires, id""",
                         (customer["id"], int(time.time())))
    return {"signed_in": True, "name": customer["name"], "email": customer["email"],
            "phone": customer["phone"] or "", "rewards": [dict(zip(row.keys(), row)) for row in rewards]}


def delete_account(db, customer_id):
    """Remove the customer. Orders stay, and so do rewards already spent on them."""
    db.execute("DELETE FROM rewards WHERE customer_id = ? AND status = 'available'", (customer_id,))
    db.execute("DELETE FROM customers WHERE id = ?", (customer_id,))


def purge(db, *, inactive_accounts=False):
    """Remove expired sessions and, in the open demo, accounts unused for 90 days."""
    instant = int(time.time())
    db.execute("DELETE FROM customer_sessions WHERE expires <= ?", (instant,))
    if inactive_accounts:
        for row in db.execute("SELECT id FROM customers WHERE last_seen <= ?", (instant - INACTIVE_SECONDS,)).fetchall():
            delete_account(db, row["id"])
