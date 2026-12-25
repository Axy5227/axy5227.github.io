"""Opt-in checkout memory scoped to a browser and matching phone number."""

from hashlib import sha256
import re
import secrets
import time


COOKIE = "restaurant_checkout"
RETENTION = 90 * 24 * 3600
PENDING = 2 * 24 * 3600


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS checkout_profiles (
            browser TEXT PRIMARY KEY, expires INTEGER NOT NULL,
            phone_key TEXT, name TEXT, consent INTEGER
        );
        CREATE TABLE IF NOT EXISTS checkout_profile_pending (
            reference TEXT PRIMARY KEY
                REFERENCES orders(reference) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
            browser TEXT NOT NULL, consent INTEGER NOT NULL, expires INTEGER NOT NULL
        );
    """)
    purge(db)


def purge(db):
    instant = int(time.time())
    db.execute("DELETE FROM checkout_profile_pending WHERE expires <= ?", (instant,))
    db.execute("DELETE FROM checkout_profiles WHERE expires <= ?", (instant,))


def digest(value):
    return sha256(value.encode()).hexdigest()


def browser_key(token):
    return digest(token) if re.fullmatch(r"[a-f0-9]{64}", token or "") else ""


def normalized_phone(phone):
    """Return the digits of a phone number in its local form, or "" when it is not a number."""
    if not isinstance(phone, str) or len(phone) > 30 or not re.fullmatch(r"[0-9+ ()-]+", phone):
        return ""
    number = "".join(c for c in phone if c.isascii() and c.isdigit())
    if not 7 <= len(number) <= 15:
        return ""
    if number.startswith("0084"):
        number = "0" + number[4:]
    elif number.startswith("84") and len(number) > 10:
        number = "0" + number[2:]
    return number


def phone_key(browser, phone):
    number = normalized_phone(phone)
    return digest(browser + ":" + number) if number else ""


def prepare(db, token):
    purge(db)
    key = browser_key(token)
    if key and db.execute("SELECT 1 FROM checkout_profiles WHERE browser = ?", (key,)).fetchone():
        return token
    token = secrets.token_hex(32)
    db.execute("INSERT INTO checkout_profiles (browser, expires) VALUES (?, ?)",
               (browser_key(token), int(time.time()) + PENDING))
    return token


def active(db, browser):
    return db.execute("SELECT * FROM checkout_profiles WHERE browser = ? AND expires > ?",
                      (browser, int(time.time()))).fetchone()


def status(db, browser):
    row = active(db, browser) if browser else None
    return {"saved": bool(row and row["name"]), "can_forget": bool(row)}


def lookup(db, browser, phone):
    key = phone_key(browser, phone)
    row = active(db, browser) if browser and key else None
    return row["name"] if row and row["phone_key"] == key else None


def forget(db, browser):
    db.execute("DELETE FROM checkout_profile_pending WHERE browser = ?", (browser,))
    db.execute("DELETE FROM checkout_profiles WHERE browser = ?", (browser,))


def request_save(db, browser, reference):
    if browser and active(db, browser):
        db.execute("INSERT INTO checkout_profile_pending VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                   (reference, browser, time.time_ns(), int(time.time()) + PENDING))


def finalize(db, reference):
    row = db.execute("""SELECT i.browser, i.consent, o.name, o.phone
                       FROM checkout_profile_pending i JOIN orders o ON o.reference = i.reference
                       WHERE i.reference = ? AND i.expires > ? AND o.status <> 'cancelled'
                         AND (o.payment IN ('cash', 'card') OR o.paid = 1)""",
                     (reference, int(time.time()))).fetchone()
    if not row:
        return
    key = phone_key(row["browser"], row["phone"])
    if key:
        db.execute("""UPDATE checkout_profiles SET name = ?, phone_key = ?, consent = ?, expires = ?
                      WHERE browser = ? AND expires > ? AND (consent IS NULL OR consent <= ?)""",
                   (row["name"], key, row["consent"], int(time.time()) + RETENTION,
                    row["browser"], int(time.time()), row["consent"]))
    db.execute("DELETE FROM checkout_profile_pending WHERE reference = ?", (reference,))

