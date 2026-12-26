"""Gift cards and their append-only balance history."""

from html import escape
import re
import secrets


VALUES = (100000, 250000, 500000, 1000000)
# One and two places at the pizza school.
SCHOOL_PRICE = 690000
SCHOOL_VALUES = (SCHOOL_PRICE, 2 * SCHOOL_PRICE)


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS gift_cards (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, token TEXT NOT NULL UNIQUE,
            request_key TEXT NOT NULL UNIQUE, value INTEGER NOT NULL CHECK (value > 0),
            balance INTEGER NOT NULL CHECK (balance >= 0 AND balance <= value),
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS gift_events (
            id INTEGER PRIMARY KEY, card_id INTEGER NOT NULL REFERENCES gift_cards(id),
            request_key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK (amount > 0), before_balance INTEGER NOT NULL,
            after_balance INTEGER NOT NULL,
            order_ref TEXT REFERENCES orders(reference) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS gift_events_by_card ON gift_events(card_id, id);
    """)


def money(amount):
    return f"{amount:,}".replace(",", ".") + " VND"


def normalize(value):
    return value.strip().upper().replace("-", "").replace(" ", "") if isinstance(value, str) else ""


def formatted(code):
    return "-".join(code[index:index + 4] for index in range(0, len(code), 4))


def valid_key(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) is not None


def card_for(db, code):
    code = normalize(code)
    if not re.fullmatch(r"[A-F0-9]{20}", code):
        return None
    return db.execute("SELECT * FROM gift_cards WHERE code = ?", (code,)).fetchone()


def integer(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 8:
        return 0
    return int(value)


def event(db, card_id, key, kind, amount, before, after, reference=""):
    db.execute("""INSERT INTO gift_events (card_id, request_key, kind, amount, before_balance, after_balance, order_ref)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""", (card_id, key, kind, amount, before, after, reference or None))


def purchase(db, form):
    key, amount = form.get("request_key", ""), integer(form.get("amount", ""))
    if not valid_key(key) or amount not in VALUES + SCHOOL_VALUES:
        raise ValueError("Choose a valid gift card amount.")
    existing = db.execute("SELECT token FROM gift_cards WHERE request_key = ?", (key,)).fetchone()
    if existing:
        return existing["token"]
    token = secrets.token_hex(24)
    row = db.execute("INSERT INTO gift_cards (code, token, request_key, value, balance) VALUES (?, ?, ?, ?, ?) RETURNING id",
                     (secrets.token_hex(10).upper(), token, key, amount, amount)).fetchone()
    event(db, row["id"], "purchase:" + key, "Purchased", amount, 0, amount)
    return token


def credit_for_order(db, code, total):
    card = card_for(db, code)
    if not card:
        raise ValueError("Gift card not found.")
    if not card["balance"] or not total:
        raise ValueError("There is no gift credit available for this order.")
    return card, min(card["balance"], total)


def debit(db, card, amount, key, kind, reference=""):
    if amount <= 0 or amount > card["balance"]:
        raise ValueError("The amount exceeds the remaining gift card balance.")
    remaining = card["balance"] - amount
    db.execute("UPDATE gift_cards SET balance = ? WHERE id = ?", (remaining, card["id"]))
    event(db, card["id"], key, kind, amount, card["balance"], remaining, reference)


def redeem(db, form):
    key = form.get("request_key", "")
    if not valid_key(key):
        raise ValueError("Start a new gift card redemption.")
    old = db.execute("SELECT card_id FROM gift_events WHERE request_key = ?", ("staff:" + key,)).fetchone()
    if old:
        return old["card_id"]
    card = card_for(db, form.get("code", ""))
    if not card:
        raise ValueError("Gift card not found.")
    amount = integer(form.get("amount", ""))
    if amount < 1:
        raise ValueError("Enter a positive whole VND amount.")
    debit(db, card, amount, "staff:" + key, "Redeemed in admin")
    return card["id"]


def return_credit(db, paid_key, refund_key, reference=""):
    """Put the amount of one debit back on its card, once."""
    row = db.execute("""SELECT e.card_id, e.amount, c.balance FROM gift_events e
                        JOIN gift_cards c ON c.id = e.card_id
                        WHERE e.request_key = ? AND NOT EXISTS (SELECT 1 FROM gift_events WHERE request_key = ?)""",
                     (paid_key, refund_key)).fetchone()
    if row:
        after = row["balance"] + row["amount"]
        db.execute("UPDATE gift_cards SET balance = ? WHERE id = ?", (after, row["card_id"]))
        event(db, row["card_id"], refund_key, "Returned after cancellation",
              row["amount"], row["balance"], after, reference)


def return_order_credit(db, reference):
    return_credit(db, "order:" + reference, "refund:" + reference, reference)


def purchase_view(error="", *, school=False):
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    def options(amounts, chosen=None):
        return "".join(f'<option value="{amount}"{" selected" if amount == chosen else ""}>{money(amount)}</option>'
                       for amount in amounts)
    return f"""<section class="panel login gift-panel">
      <h1>Buy a gift card</h1>
      <p>The gift card code will appear on the confirmation page. Write it down or save the confirmation link.</p>
      {alert}
      <form method="post" action="/gift-cards">
        <input type="hidden" name="request_key" value="{secrets.token_hex(16)}">
        <label><span id="gift-amount-label">Gift card amount</span><select name="amount" aria-labelledby="gift-amount-label">{options(VALUES)}
          <optgroup label="Pizza school, one or two places">{options(SCHOOL_VALUES, SCHOOL_PRICE if school else None)}</optgroup></select></label>
        <button>Buy gift card</button>
      </form>
    </section>"""


def receipt_view(card):
    return f"""<section class="panel login gift-panel gift-receipt">
      <h1>Gift card ready</h1>
      <p id="gift-code-label">Gift card code</p><output class="gift-code" aria-labelledby="gift-code-label">{formatted(card["code"])}</output>
      <p><strong>Write down this code.</strong> <span>Keep the code private or share it only with the recipient.</span></p>
      <dl class="order-summary">
        <div><dt>Original value</dt><dd>{money(card["value"])}</dd></div>
        <div><dt>Remaining gift balance</dt><dd>{money(card["balance"])}</dd></div>
      </dl>
      <p>Use the code at checkout or show it to staff. Save this link to check the balance later.</p>
      <div class="receipt-actions"><a class="button" href="/">Back to menu</a><a href="/gift-cards">Buy another gift card</a></div>
    </section>"""


def admin_view(db, csrf, selected="", saved=False, error=""):
    card_id = integer(selected)
    current = db.execute("SELECT * FROM gift_cards WHERE id = ?", (card_id,)).fetchone() if card_id else None
    cards = db.execute("SELECT id, code, value, balance FROM gift_cards ORDER BY id DESC LIMIT 30").fetchall()
    entries = "".join(
        f'<li><a href="/admin/gift-cards?card={row["id"]}#gift-history">•••• {row["code"][-4:]}</a>'
        f'<span>{money(row["balance"])}</span></li>' for row in cards)
    recent = f'<ul class="gift-list">{entries}</ul>' if entries else '<p>No gift cards yet.</p>'
    history = ""
    if current:
        rows = db.execute("SELECT * FROM gift_events WHERE card_id = ? ORDER BY id DESC", (current["id"],))
        events = "".join(f"""<article class="gift-event">
          <h3>{row["kind"]}</h3>
          <p class="field-help">{row["created"][:16]} UTC</p>
          <dl class="order-summary">
            <div><dt>Amount</dt><dd>{money(row["amount"])}</dd></div>
            <div><dt>Balance before</dt><dd>{money(row["before_balance"])}</dd></div>
            <div><dt>Balance after</dt><dd>{money(row["after_balance"])}</dd></div>
          </dl>
          {f'<p><span>Order number</span> #{escape(row["order_ref"])}</p>' if row["order_ref"] else ''}
        </article>""" for row in rows)
        history = f"""<section class="panel availability" id="gift-history">
          <h2>Gift card history</h2><p>•••• {current["code"][-4:]}</p>
          <dl class="order-summary"><div><dt>Remaining gift balance</dt><dd>{money(current["balance"])}</dd></div></dl>
          {events}</section>"""
    note = '<p class="confirmation" role="status">Gift card redemption recorded.</p>' if saved else ""
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    form_token = f'<input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">'
    return f"""<section class="gift-admin"><div class="staff-heading"><h1>Gift cards</h1></div>
      <p class="field-help">Gift cards and balance history</p>{note}{alert}
      <div class="gift-admin-grid">
        <section class="panel availability">
          <h2>Redeem a gift card</h2>
          <form method="post" action="/admin/gift-cards/redeem">{form_token}
            <input type="hidden" name="request_key" value="{secrets.token_hex(16)}">
            <label>Gift card code<input name="code" autocomplete="off" maxlength="32" required></label>
            <label>Amount in VND<input name="amount" type="number" min="1" max="{max(VALUES + SCHOOL_VALUES)}" step="1" required></label>
            <button>Record redemption</button>
          </form>
        </section>
        <section class="panel availability">
          <h2>Find a gift card</h2>
          <form method="post" action="/admin/gift-cards/find">{form_token}
            <label>Gift card code<input name="code" autocomplete="off" maxlength="32" required></label>
            <button class="secondary">Check balance</button>
          </form>
          <h3>Recent gift cards</h3>{recent}
        </section>
      </div>{history}</section>"""

