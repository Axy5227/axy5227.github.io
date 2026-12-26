"""Pizza school: evenings with a fixed number of places that guests book online.

The seats are counted while the write lock is held, so an evening cannot be overbooked.
Guests pay at the restaurant, or with a gift card when they book.
"""

from datetime import date, datetime, timedelta
from html import escape
import secrets

import bookings
import gifts
import guests
import migrations
import operations
from storage import INTEGRITY_ERRORS


SEATS = 12
MAX_SEATS = 40
MAX_PRICE = 5_000_000
CLOCK = ("18:00", "21:00")
FIRST = ("2027-01-11", "2027-01-18", "2027-01-25", "2027-02-01")
STATES = {"confirmed": "Confirmed", "cancelled": "Cancelled"}


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS class_evenings (
            id INTEGER PRIMARY KEY, starts_at TEXT NOT NULL UNIQUE, ends_at TEXT NOT NULL,
            seats INTEGER NOT NULL CHECK (seats > 0), price INTEGER NOT NULL CHECK (price > 0),
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'cancelled'))
        );
        CREATE TABLE IF NOT EXISTS class_bookings (
            id INTEGER PRIMARY KEY, reference TEXT NOT NULL UNIQUE, token TEXT NOT NULL UNIQUE,
            request_id TEXT NOT NULL UNIQUE,
            evening_id INTEGER NOT NULL REFERENCES class_evenings(id),
            guests INTEGER NOT NULL CHECK (guests > 0),
            name TEXT NOT NULL, phone TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            total INTEGER NOT NULL CHECK (total > 0),
            gift_amount INTEGER NOT NULL DEFAULT 0 CHECK (gift_amount >= 0 AND gift_amount <= total),
            status TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled')),
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS class_bookings_by_evening ON class_bookings(evening_id);
    """)
    if migrations.once(db, "2026-12-first-pizza-school"):
        db.executemany("""INSERT INTO class_evenings (starts_at, ends_at, seats, price) VALUES (?, ?, ?, ?)
                          ON CONFLICT (starts_at) DO NOTHING""",
                       [(moment(day, CLOCK[0]), moment(day, CLOCK[1]), SEATS, gifts.SCHOOL_PRICE) for day in FIRST])


def moment(day, clock):
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=operations.LOCAL_ZONE).isoformat()


def evenings(db, since=None):
    """Evenings from now on, each with the number of places that are taken."""
    since = since or bookings.now().isoformat()
    return db.execute("""SELECT e.*, (SELECT COALESCE(SUM(b.guests), 0) FROM class_bookings b
                                      WHERE b.evening_id = e.id AND b.status = 'confirmed') AS taken
                         FROM class_evenings e WHERE e.starts_at > ? ORDER BY e.starts_at""", (since,)).fetchall()


def left(evening):
    return max(0, evening["seats"] - evening["taken"])


def find(db, value):
    """An upcoming evening that is still on, or None."""
    return next((row for row in evenings(db) if str(row["id"]) == value and row["status"] == "open"), None)


def book(db, form, *, gift_cards=True):
    """Book places on an evening and return the token of the private page. Needs the write lock."""
    key = guests.request_id(form)
    existing = db.execute("SELECT token FROM class_bookings WHERE request_id = ?", (key,)).fetchone()
    if existing:
        return existing["token"]
    evening = find(db, form.get("evening", ""))
    if not evening:
        raise ValueError("This evening can no longer be booked. Choose another one.")
    try:
        number = bookings.integer(form.get("guests", ""), 1, left(evening))
    except ValueError:
        raise ValueError("There are not enough places left on this evening.") from None
    name, phone = guests.contact(form)
    note = guests.text(form, "note", 300)
    total, credit = evening["price"] * number, 0
    reference = secrets.token_hex(5).upper()
    if form.get("gift_code", "").strip():
        if not gift_cards:
            raise ValueError("Gift cards unavailable")
        card = gifts.card_for(db, form["gift_code"])
        if not card:
            raise ValueError("Gift card not found.")
        if not card["balance"]:
            raise ValueError("There is no money left on this gift card.")
        credit = min(card["balance"], total)
        gifts.debit(db, card, credit, "class:" + reference, "Used for the pizza school")
    token = secrets.token_hex(24)
    db.execute("""INSERT INTO class_bookings (reference, token, request_id, evening_id, guests, name, phone, note, total, gift_amount)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (reference, token, key, evening["id"], number, name, phone, note, total, credit))
    return token


def by_token(db, token):
    if not bookings.identifier(token, 48):
        return None
    return db.execute("""SELECT b.*, e.starts_at, e.ends_at FROM class_bookings b
                         JOIN class_evenings e ON e.id = b.evening_id WHERE b.token = ?""", (token,)).fetchone()


def private_url(token):
    return "/pizza-school-booking?booking=" + token


def cancel(db, booking):
    """Cancel one booking and put its gift card amount back on the card."""
    db.execute("UPDATE class_bookings SET status = 'cancelled' WHERE id = ?", (booking["id"],))
    gifts.return_credit(db, "class:" + booking["reference"], "class-refund:" + booking["reference"])


def create(db, form):
    try:
        day = date.fromisoformat(form.get("date", ""))
        if not bookings.now().date() < day <= bookings.now().date() + timedelta(days=365):
            raise ValueError
    except ValueError:
        raise ValueError("Choose a date from tomorrow and within a year.") from None
    start, end = form.get("from", ""), form.get("to", "")
    if not operations.CLOCK.fullmatch(start) or not operations.CLOCK.fullmatch(end) or start >= end:
        raise ValueError("Set a start time and a later end time.")
    try:
        seats = bookings.integer(form.get("seats", ""), 1, MAX_SEATS)
        price = guests.amount(form.get("price", ""), 1, MAX_PRICE)
    except ValueError:
        raise ValueError("Enter 1 to 40 places and a price of at most 5,000,000 VND.") from None
    try:
        with db.savepoint():
            db.execute("INSERT INTO class_evenings (starts_at, ends_at, seats, price) VALUES (?, ?, ?, ?)",
                       (moment(day.isoformat(), start), moment(day.isoformat(), end), seats, price))
    except INTEGRITY_ERRORS:
        raise ValueError("There is already an evening at this time.") from None


def update(db, form):
    """Create an evening, or cancel an evening or one booking."""
    action = form.get("action")
    if action == "create":
        create(db, form)
        return
    if form.get("confirm") != "1":
        raise ValueError("Tick the box to confirm the cancellation.")
    if action == "cancel-evening":
        evening = find(db, form.get("evening", ""))
        if evening:
            db.execute("UPDATE class_evenings SET status = 'cancelled' WHERE id = ?", (evening["id"],))
            for booking in db.execute("SELECT * FROM class_bookings WHERE evening_id = ? AND status = 'confirmed'",
                                      (evening["id"],)).fetchall():
                cancel(db, booking)
            return
    elif action == "cancel-booking":
        booking = db.execute("""SELECT b.* FROM class_bookings b JOIN class_evenings e ON e.id = b.evening_id
                                WHERE b.reference = ? AND b.status = 'confirmed' AND e.starts_at > ?""",
                             (form.get("reference", ""), bookings.now().isoformat())).fetchone()
        if booking:
            cancel(db, booking)
            return
    raise ValueError("This has already been cancelled or is over. Reload the page.")


def booked(db):
    """Guests on upcoming evenings, for the admin menu."""
    return sum(row["taken"] for row in evenings(db) if row["status"] == "open")


def facts(db):
    """What the chatbot knows about the pizza school."""
    lines = ["PIZZA SCHOOL: guests shape, top and bake their own pizza with the chefs. Book on the \"Pizza school\" page and pay "
             "at the restaurant or with a gift card. The price per person includes the pizza and a drink. "
             "A place can be given as a gift card. Evenings (Vietnam time):"]
    for row in evenings(db):
        if row["status"] == "open":
            places = f"{left(row)} places left" if left(row) else "FULL"
            lines.append(f"- {date.fromisoformat(row['starts_at'][:10]):%A} {row['starts_at'][:10]}, "
                         f"{clock(row)}: {gifts.money(row['price'])} per person, {places}")
    return "\n".join(lines if len(lines) > 1 else lines + ["- No evenings are planned right now."])


def clock(row):
    return f'{bookings.display_time(row["starts_at"])}–{bookings.display_time(row["ends_at"])}'


def places_left(row):
    number = left(row)
    if not number:
        return "<span>Fully booked</span>"
    return f'<strong data-user-content>{number}</strong> <span>{"place left" if number == 1 else "places left"}</span>'


def page(db, form=None, error="", *, gift_cards=True):
    form = form or {}
    chosen = find(db, form.get("evening", ""))
    if form.get("evening") and not error and (not chosen or not left(chosen)):
        error = "This evening can no longer be booked. Choose another one."
    listed = "".join(f"""<li{' class="chosen"' if chosen and row["id"] == chosen["id"] else ""}>
          <div><strong>{guests.day_label(row["starts_at"])}</strong>
            <p><span data-user-content>{clock(row)} · {gifts.money(row["price"])}</span> · {places_left(row)}</p></div>
          {f'<a class="button secondary" href="/pizza-school?evening={row["id"]}#book">Choose</a>' if left(row) else ""}</li>"""
                     for row in evenings(db) if row["status"] == "open")
    listed = f'<ul class="evenings">{listed}</ul>' if listed else "<p>New evenings are on the way. Look in again soon.</p>"
    if chosen and left(chosen):
        gift = ("""<label><span>Gift card code</span> <span class="optional">(optional)</span><input name="gift_code" autocomplete="off" maxlength="32" value="%s" aria-describedby="school-gift-help"></label>
            <p class="field-help" id="school-gift-help">We take the amount from the card. You pay any difference at the restaurant.</p>"""
                % guests.value(form, "gift_code")) if gift_cards else ""
        numbers = [(number, number) for number in range(1, left(chosen) + 1)]
        body = f"""<h2>{guests.day_label(chosen["starts_at"])}</h2>
          <p><strong data-user-content>{gifts.money(chosen["price"])}</strong> <span>per person, with pizza and a drink.</span></p>{guests.alert(error)}
          <form method="post" action="/pizza-school">{guests.request_field(form)}<input type="hidden" name="evening" value="{chosen["id"]}">
            <label><span id="school-guests">Guests</span><select name="guests" aria-labelledby="school-guests">{guests.options(numbers, form.get("guests", min(2, left(chosen))))}</select></label>
            {guests.contact_fields(form)}
            <label><span>Allergies or requests</span> <span class="optional">(optional)</span><textarea name="note" rows="2" maxlength="300" data-user-content>{escape(form.get("note", ""))}</textarea></label>
            {gift}<button class="primary">Book the evening</button></form>"""
    else:
        body = f"""<h2>How it works</h2>{guests.alert(error)}
          <p>Choose an evening, and tell us how many you are. You pay at the restaurant.</p>
          <p>You need no experience. We have aprons, dough and toppings ready.</p>"""
    give = ('<p class="give"><a href="/gift-cards?for=school">Give an evening as a gift card</a></p>' if gift_cards else "")
    return f"""<div class="offer-page"><h1>Pizza school</h1>
      <p class="offer-lead">One evening, one dough, your own pizza. Our chefs show you how to stretch, top and bake it in a 485°C oven.</p>
      <div class="offer-columns">
        <div><img src="/school.webp" width="1160" height="773" alt="Two hands pressing out pizza dough on a floured marble table">
          <h2>Choose an evening</h2><p class="field-help">Vietnam local time</p>{listed}</div>
        <section class="panel" id="book">{body}{give}</section>
      </div></div>"""


def payment(row):
    """The price, the gift card amount and what is left to pay."""
    lines = f'<div><dt>Total</dt><dd>{gifts.money(row["total"])}</dd></div>'
    if row["gift_amount"]:
        label = "Gift card applied" if row["status"] == "confirmed" else "Gift credit returned"
        lines += f'<div><dt>{label}</dt><dd>{gifts.money(row["gift_amount"])}</dd></div>'
    if row["status"] == "confirmed":
        lines += f'<div><dt>Pay at the restaurant</dt><dd>{gifts.money(row["total"] - row["gift_amount"])}</dd></div>'
    return lines


def confirmation_view(row, restaurant_location):
    confirmed = row["status"] == "confirmed"
    note = (f'<div><dt>Allergies or requests</dt><dd data-user-content>{escape(row["note"])}</dd></div>' if row["note"] else "")
    message = ("<p>Contact the restaurant if you need to change or cancel your booking.</p>" if confirmed
               else '<p class="confirmation" role="status">This booking is cancelled. You are welcome to choose another evening.</p>')
    return f"""<section class="panel login booking-panel">
      <h1>{"Your evening is booked" if confirmed else "Booking cancelled"}</h1>
      <dl class="order-summary">
        <div><dt>Booking reference</dt><dd>#{row["reference"]}</dd></div>
        <div><dt>Booking status</dt><dd><span class="pill">{STATES[row["status"]]}</span></dd></div>
        <div><dt>Date</dt><dd>{guests.day_label(row["starts_at"])}</dd></div>
        <div><dt>Time</dt><dd>{clock(row)} <small>Vietnam local time</small></dd></div>
        <div><dt>Guests</dt><dd>{row["guests"]}</dd></div>{payment(row)}{note}
      </dl>
      {message}{restaurant_location}
      <p>Save this link to check your booking status later.</p>
      <div class="receipt-actions"><a class="button" href="{private_url(row["token"])}">Refresh booking status</a>
        <a href="/pizza-school">Pizza school</a></div>
    </section>"""


def admin_booking(row, token):
    note = f'<p class="booking-note" data-user-content>{escape(row["note"])}</p>' if row["note"] else ""
    return f"""<li><div><strong data-user-content>{escape(row["name"])}</strong> · <span data-user-content>{escape(row["phone"])}</span>
          <p><span>Guests</span> {row["guests"]} · #{row["reference"]}</p><dl class="order-summary">{payment(row)}</dl>{note}</div>
        <details><summary>Cancel booking</summary><form method="post" action="/admin/school">{token}
          <input type="hidden" name="reference" value="{row["reference"]}">
          <label class="admin-check"><input type="checkbox" name="confirm" value="1" required> The guest knows it is cancelled</label>
          <button class="secondary" name="action" value="cancel-booking">Cancel booking</button></form></details></li>"""


def admin_view(db, csrf, *, saved=False, error="", form=None):
    form = form or {}
    token = f'<input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">'
    upcoming = evenings(db, (bookings.now() - timedelta(hours=12)).isoformat())
    people = {}
    for row in db.execute("SELECT * FROM class_bookings WHERE status = 'confirmed' ORDER BY id"):
        people.setdefault(row["evening_id"], []).append(row)
    cards = ""
    for row in upcoming:
        guests_booked = "".join(admin_booking(entry, token) for entry in people.get(row["id"], ()))
        body = f'<ul class="evening-guests">{guests_booked}</ul>' if guests_booked else "<p>No bookings yet.</p>"
        if row["status"] == "open":
            state = f'<p>{places_left(row)} · {row["taken"]}/{row["seats"]}</p>'
            body += f"""<details><summary>Cancel the evening</summary><form method="post" action="/admin/school">{token}
              <input type="hidden" name="evening" value="{row["id"]}">
              <p class="field-help">All bookings are cancelled, and gift card amounts go back on the cards. No message is sent, so call the guests.</p>
              <label class="admin-check"><input type="checkbox" name="confirm" value="1" required> Yes, cancel the evening</label>
              <button class="secondary" name="action" value="cancel-evening">Cancel the evening</button></form></details>"""
        else:
            state, body = '<p><span class="pill">Cancelled</span></p>', ""
        cards += f"""<article class="panel event-card"><h2>{guests.day_label(row["starts_at"])}</h2>
          <p>{clock(row)} · {gifts.money(row["price"])}</p>{state}{body}</article>"""
    note = '<p class="confirmation" role="status">Changes saved.</p>' if saved else ""
    tomorrow = bookings.now().date() + timedelta(days=1)

    def field(key, default):
        return escape(str(form.get(key, default)), quote=True)

    return f"""<section class="school-admin"><div class="staff-heading"><h1>Pizza school</h1></div>{note}{guests.alert(error)}
      <section class="panel availability"><h2>Add an evening</h2>
        <form method="post" action="/admin/school">{token}
          <div class="service-fields">
            <label>Date<input name="date" type="date" min="{tomorrow}" value="{field("date", "")}" required></label>
            <label>From<input name="from" type="time" value="{field("from", CLOCK[0])}" required></label>
            <label>To<input name="to" type="time" value="{field("to", CLOCK[1])}" required></label>
            <label>Places<input name="seats" type="number" min="1" max="{MAX_SEATS}" value="{field("seats", SEATS)}" required></label>
            <label>Price per person in VND<input name="price" type="number" min="1" max="{MAX_PRICE}" value="{field("price", gifts.SCHOOL_PRICE)}" required></label>
          </div><button name="action" value="create">Add evening</button></form></section>
      <div class="event-list">{cards or "<p>No evenings are planned.</p>"}</div></section>"""
