"""Enquiries about events and catering, and the offers the staff write to them.

A guest sends an enquiry and gets a private page. The staff's offer appears there, and
the guest accepts or declines it. Nothing is paid online.
"""

from datetime import timedelta
from hashlib import sha256
from html import escape
import re
import secrets

import bookings
import gifts
import guests


KINDS = {"company": "Company event", "birthday": "Birthday", "wedding": "Wedding", "other": "Other party"}
PLACES = {"restaurant": "At the restaurant", "guest": "At another address"}
STATES = {"new": "Waiting for an offer", "offered": "Offer ready", "accepted": "Accepted", "declined": "Declined"}
ORDER = tuple(STATES)
GUESTS = (10, 300)
DAYS_NOTICE = 3
DAYS_AHEAD = 365
MAX_PRICE = 500_000_000
FACTS = (f"EVENTS AND CATERING: for groups of {GUESTS[0]} to {GUESTS[1]} guests, at the restaurant or at another address. "
         f"The guest sends an enquiry on the \"Events & catering\" page at least {DAYS_NOTICE} days before the event. "
         "The restaurant writes an offer with a menu and a price, which the guest reads and accepts on a private page. "
         "It is paid at the event. There are no fixed prices, so never name one.")


def initialize(db):
    db.executescript(f"""
        CREATE TABLE IF NOT EXISTS event_requests (
            id INTEGER PRIMARY KEY, reference TEXT NOT NULL UNIQUE, token TEXT NOT NULL UNIQUE,
            request_id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL, place TEXT NOT NULL, event_date TEXT NOT NULL,
            guests INTEGER NOT NULL CHECK (guests > 0), company TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL, phone TEXT NOT NULL, email TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ({", ".join(repr(state) for state in STATES)})),
            offer TEXT NOT NULL DEFAULT '', price INTEGER CHECK (price > 0),
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS event_requests_by_date ON event_requests(event_date);
    """)


def private_url(token):
    return "/event-request?request=" + token


def by_token(db, token):
    if not bookings.identifier(token, 48):
        return None
    return db.execute("SELECT * FROM event_requests WHERE token = ?", (token,)).fetchone()


def day_bounds():
    today = bookings.now().date()
    return today + timedelta(days=DAYS_NOTICE), today + timedelta(days=DAYS_AHEAD)


def send(db, form):
    """Save an enquiry and return the token of its private page."""
    key = guests.request_id(form)
    existing = db.execute("SELECT token FROM event_requests WHERE request_id = ?", (key,)).fetchone()
    if existing:
        return existing["token"]
    kind, place = form.get("kind"), form.get("place")
    if kind not in KINDS or place not in PLACES:
        raise ValueError("Choose the type of event and where it is.")
    first, last = day_bounds()
    try:
        day = bookings.date.fromisoformat(form.get("date", ""))
        if not first <= day <= last:
            raise ValueError
    except ValueError:
        raise ValueError("Choose a date at least three days ahead and within a year.") from None
    try:
        number = bookings.integer(form.get("guests", ""), *GUESTS)
    except ValueError:
        raise ValueError("Enter between 10 and 300 guests.") from None
    name, phone = guests.contact(form)
    email = form.get("email", "").strip()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("Enter a valid email address.")
    token = secrets.token_hex(24)
    db.execute("""INSERT INTO event_requests (reference, token, request_id, kind, place, event_date, guests, company,
                                              name, phone, email, message)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (secrets.token_hex(5).upper(), token, key, kind, place, day.isoformat(), number,
                guests.text(form, "company", 80), name, phone, email, guests.text(form, "message", 1000)))
    return token


def fingerprint(row):
    """Identifies the offer a guest read, so an answer never applies to a newer one."""
    return sha256(f'{row["price"]}|{row["offer"]}'.encode()).hexdigest()[:32]


def answer(db, row, form):
    choice = {"accept": "accepted", "decline": "declined"}.get(form.get("answer"))
    if not choice or row["status"] != "offered" or form.get("offer") != fingerprint(row):
        raise ValueError("The offer has changed. Read it again before you answer.")
    if row["event_date"] < bookings.now().date().isoformat():
        raise ValueError("The date of this event has passed.")
    db.execute("UPDATE event_requests SET status = ? WHERE id = ?", (choice, row["id"]))


def update(db, form):
    """Send an offer, change it before the guest answers, or decline the enquiry."""
    row = db.execute("SELECT * FROM event_requests WHERE reference = ?", (form.get("reference", ""),)).fetchone()
    if not row or row["status"] == "declined" or row["status"] != form.get("status"):
        raise ValueError("The enquiry has changed. Read it again before you answer.")
    if form.get("action") == "decline":
        db.execute("UPDATE event_requests SET status = 'declined' WHERE id = ?", (row["id"],))
        return
    if row["status"] == "accepted":
        raise ValueError("The guest has accepted this offer, so it cannot be changed.")
    offer = guests.text(form, "offer", 1500)
    try:
        price = guests.amount(form.get("price", ""), 1, MAX_PRICE)
    except ValueError:
        price = 0
    if not offer or not price:
        raise ValueError("Write what the offer includes and the full price in VND.")
    db.execute("UPDATE event_requests SET status = 'offered', offer = ?, price = ? WHERE id = ?", (offer, price, row["id"]))


def waiting(db):
    return db.execute("SELECT COUNT(*) FROM event_requests WHERE status = 'new'").fetchone()[0]


def form_view(form=None, error=""):
    form = form or {}
    first, last = day_bounds()
    return f"""<div class="offer-page"><h1>Events &amp; catering</h1>
      <p class="offer-lead">Tell us about your day. We put together a menu and a price, and you find the offer on your own private page.</p>
      <div class="offer-columns">
        <section class="panel"><h2>Your event</h2>{guests.alert(error)}
          <form method="post" action="/events">{guests.request_field(form)}
            <div class="offer-fields">
              <label><span id="event-kind">Type of event</span><select name="kind" aria-labelledby="event-kind">{guests.options(KINDS.items(), form.get("kind"))}</select></label>
              <label><span id="event-place">Where</span><select name="place" aria-labelledby="event-place">{guests.options(PLACES.items(), form.get("place"))}</select></label>
              <label>Date<input name="date" type="date" min="{first}" max="{last}" value="{guests.value(form, "date")}" required></label>
              <label>Guests<input name="guests" type="number" min="{GUESTS[0]}" max="{GUESTS[1]}" value="{guests.value(form, "guests")}" required></label>
              {guests.contact_fields(form)}
              <label>Email<input name="email" type="email" autocomplete="email" maxlength="254" value="{guests.value(form, "email")}" required></label>
              <label><span>Company</span> <span class="optional">(optional)</span><input name="company" autocomplete="organization" maxlength="80" value="{guests.value(form, "company")}"></label>
            </div>
            <label><span>What do you have in mind?</span> <span class="optional">(optional)</span><textarea name="message" rows="4" maxlength="1000" data-user-content>{escape(form.get("message", ""))}</textarea></label>
            <button class="primary">Send enquiry</button>
          </form></section>
        <div><img src="/hero.webp" alt="">
          <ol class="offer-steps">
            <li><strong>You send the enquiry</strong> <span>You get a number and a private link. Save the link.</span></li>
            <li><strong>We write an offer</strong> <span>It appears on your private page. We call if we have questions.</span></li>
            <li><strong>You accept</strong> <span>The date is yours, and you pay at the event.</span></li>
          </ol></div>
      </div></div>"""


def facts(row):
    company = f'<div><dt>Company</dt><dd data-user-content>{escape(row["company"])}</dd></div>' if row["company"] else ""
    message = (f'<div><dt>Message</dt><dd class="written" data-user-content>{escape(row["message"])}</dd></div>'
               if row["message"] else "")
    return f"""<div><dt>Date</dt><dd>{guests.day_label(row["event_date"])}</dd></div>
        <div><dt>Guests</dt><dd>{row["guests"]}</dd></div>
        <div><dt>Type of event</dt><dd>{KINDS[row["kind"]]}</dd></div>
        <div><dt>Where</dt><dd>{PLACES[row["place"]]}</dd></div>{company}{message}"""


def request_view(row, restaurant_location, error=""):
    status = row["status"]
    offer = ""
    if status == "new":
        offer = "<p>We have your enquiry and are writing an offer. Come back to this page to read it.</p>"
    elif row["price"]:
        buttons = f"""<form method="post" action="/event-request">
            <input type="hidden" name="request" value="{row["token"]}"><input type="hidden" name="offer" value="{fingerprint(row)}">
            <div class="receipt-actions"><button class="primary" name="answer" value="accept">Accept the offer</button>
            <button class="secondary" name="answer" value="decline">Decline the offer</button></div></form>""" if status == "offered" else ""
        offer = f"""<section class="offer-text"><h2>Our offer</h2><p class="written" data-user-content>{escape(row["offer"])}</p>
          <div class="total"><span>Full price</span><strong>{gifts.money(row["price"])}</strong></div>{buttons}</section>"""
    note = {"accepted": "The date is yours. You pay at the event.",
            "declined": "This enquiry is closed. You are welcome to send a new one."}.get(status)
    return f"""<section class="panel login booking-panel">
      <h1>Your event enquiry</h1>{guests.alert(error)}
      <dl class="order-summary">
        <div><dt>Enquiry number</dt><dd>#{row["reference"]}</dd></div>
        <div><dt>Status</dt><dd><span class="pill">{STATES[status]}</span></dd></div>
        {facts(row)}
      </dl>
      {offer}{f'<p class="confirmation" role="status">{note}</p>' if note else ""}
      {restaurant_location}
      <p>Save this link. The offer and your answer are shown here.</p>
      <div class="receipt-actions"><a class="button secondary" href="{private_url(row["token"])}">Refresh the page</a>
        <a href="/">Back to menu</a></div>
    </section>"""


def admin_card(row, token, draft):
    status = row["status"]
    hidden = f'{token}<input type="hidden" name="reference" value="{row["reference"]}"><input type="hidden" name="status" value="{status}">'
    forms = ""
    if status in ("new", "offered"):
        offer, price = draft.get("offer", row["offer"]), draft.get("price", row["price"] or "")
        forms = f"""<form method="post" action="/admin/events">{hidden}
            <label>What the offer includes<textarea name="offer" rows="4" maxlength="1500" required data-user-content>{escape(offer)}</textarea></label>
            <label>Full price in VND<input name="price" type="number" min="1" max="{MAX_PRICE}" step="1" value="{escape(str(price), quote=True)}" required></label>
            <button name="action" value="offer">{"Send offer" if status == "new" else "Change offer"}</button></form>"""
    elif row["price"]:
        forms = (f'<p class="written" data-user-content>{escape(row["offer"])}</p>'
                 f'<p><span>Full price</span> <strong>{gifts.money(row["price"])}</strong></p>')
    if status != "declined":
        forms += f"""<details><summary>Decline or cancel</summary><form method="post" action="/admin/events">{hidden}
            <p class="field-help">The guest sees on the private page that the enquiry is closed. Call the guest first.</p>
            <button class="secondary" name="action" value="decline">Close the enquiry</button></form></details>"""
    return f"""<article class="panel event-card" id="event-{row["reference"]}">
      <div class="staff-heading"><h2>#{row["reference"]}</h2><span class="pill">{STATES[status]}</span></div>
      <dl class="order-summary">{facts(row)}
        <div><dt>Name</dt><dd data-user-content>{escape(row["name"])}</dd></div>
        <div><dt>Phone</dt><dd data-user-content>{escape(row["phone"])}</dd></div>
        <div><dt>Email</dt><dd data-user-content>{escape(row["email"])}</dd></div></dl>
      {forms}<p><a href="{private_url(row["token"])}">Open the guest's page</a></p></article>"""


def admin_view(db, csrf, *, saved=False, error="", form=None):
    form = form or {}
    token = f'<input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">'
    rows = db.execute("SELECT * FROM event_requests ORDER BY event_date DESC, id DESC LIMIT 200").fetchall()
    # Enquiries that need an answer come first, and then the next event.
    today = bookings.now().date().isoformat()
    rows.sort(key=lambda row: (row["event_date"] < today, ORDER.index(row["status"]), row["event_date"]))
    cards = "".join(admin_card(row, token, form if form.get("reference") == row["reference"] else {}) for row in rows)
    note = '<p class="confirmation" role="status">Changes saved.</p>' if saved else ""
    return f"""<section class="events-admin"><div class="staff-heading"><h1>Event enquiries</h1></div>
      <p class="field-help">Write an offer, and the guest reads it on the private page. No email is sent, so call the guest when the offer is ready.</p>
      {note}{guests.alert(error)}
      <div class="event-list">{cards or "<p>No enquiries yet.</p>"}</div></section>"""
