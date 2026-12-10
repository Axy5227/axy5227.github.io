"""Table reservation storage, capacity and views."""

from datetime import date, datetime, timedelta
from html import escape
import re
import secrets

import operations


DAYS_AHEAD = 30
INTERVAL = timedelta(minutes=30)
VISIT = timedelta(minutes=90)
LEAD = timedelta(minutes=30)
STATES = {
    "confirmed": "Confirmed",
    "seated": "Seated",
    "completed": "Completed",
    "cancelled": "Cancelled",
    "no_show": "No show",
}
TRANSITIONS = {
    "confirmed": {"seated": "Mark seated", "cancelled": "Cancel booking", "no_show": "Mark no show"},
    "seated": {"completed": "Complete booking", "cancelled": "Cancel booking"},
    "completed": {},
    "cancelled": {},
    "no_show": {},
}


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS booking_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            seats INTEGER NOT NULL, max_party INTEGER NOT NULL, enabled INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO booking_settings VALUES (1, 24, 8, 1);
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY,
            reference TEXT NOT NULL UNIQUE, token TEXT NOT NULL UNIQUE,
            request_id TEXT NOT NULL UNIQUE, starts_at TEXT NOT NULL, ends_at TEXT NOT NULL,
            guests INTEGER NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'confirmed'
        );
        CREATE INDEX IF NOT EXISTS bookings_by_time ON bookings(starts_at);
    """)


def settings(db):
    return db.execute("SELECT seats, max_party, enabled FROM booking_settings WHERE id = 1").fetchone()


def now():
    return datetime.now(operations.LOCAL_ZONE)


def day_bounds(instant):
    first = instant.date()
    return first, first + timedelta(days=DAYS_AHEAD - 1)


def identifier(value, length):
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{length}}}", value) is not None


def integer(value, minimum, maximum):
    if not value.isascii() or not value.isdecimal() or len(value) > 3:
        raise ValueError
    number = int(value)
    if not minimum <= number <= maximum:
        raise ValueError
    return number


def open_times(db, day, guests, instant, service, config):
    first, last = day_bounds(instant)
    if not first <= day <= last or not config["enabled"] or not 1 <= guests <= config["max_party"]:
        return []
    midnight = datetime.combine(day, datetime.min.time(), operations.LOCAL_ZONE)
    hours = operations.hours_for(service, midnight)
    if not hours:
        return []
    opening, closing = (midnight + timedelta(hours=int(value[:2]), minutes=int(value[3:])) for value in hours)
    # A service exception may start at an arbitrary minute. Keep public arrival times on the half hour.
    minute = opening.hour * 60 + opening.minute
    start = midnight + timedelta(minutes=((minute + 29) // 30) * 30)
    occupancy = {}
    for row in db.execute("""
        SELECT starts_at, ends_at, guests FROM bookings
        WHERE starts_at < ? AND ends_at > ? AND status IN ('confirmed', 'seated')
    """, (closing.isoformat(), opening.isoformat())):
        begins, ends = (datetime.fromisoformat(row[key]) for key in ("starts_at", "ends_at"))
        while begins < ends:
            occupancy[begins] = occupancy.get(begins, 0) + row["guests"]
            begins += INTERVAL
    slots = []
    while start + VISIT <= closing:
        if start >= instant + LEAD and all(
            occupancy.get(start + offset * INTERVAL, 0) + guests <= config["seats"]
            for offset in range(VISIT // INTERVAL)
        ):
            slots.append(start.isoformat())
        start += INTERVAL
    return slots


def private_url(token):
    return f"/booking-confirmation?booking={token}"


def book(db, form):
    key = form.get("request_id", "")
    if not identifier(key, 32):
        return None, "Please start a new booking.", 400
    previous = db.execute("SELECT token FROM bookings WHERE request_id = ?", (key,)).fetchone()
    if previous:
        return previous["token"], "", 303
    config = settings(db)
    instant = now()
    try:
        day = date.fromisoformat(form.get("date", ""))
        guests = integer(form.get("guests", ""), 1, config["max_party"])
    except ValueError:
        return None, "Choose a valid date and party size.", 400
    name, phone = (form.get(field, "").strip() for field in ("name", "phone"))
    if (not 1 <= len(name) <= 80 or len(phone) > 30 or any(c not in "0123456789+ ()-" for c in phone)
            or not 7 <= sum(c.isdigit() for c in phone) <= 15):
        return None, "Enter your name and a valid phone number.", 400
    slot = form.get("time", "")
    if slot not in open_times(db, day, guests, instant, operations.settings(db), config):
        return None, "This table time is no longer available. Choose another time.", 409
    token = secrets.token_hex(24)
    end = (datetime.fromisoformat(slot) + VISIT).isoformat()
    db.execute("""INSERT INTO bookings (reference, token, request_id, starts_at, ends_at, guests, name, phone)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
               (secrets.token_hex(5).upper(), token, key, slot, end, guests, name, phone))
    return token, "", 303


def change_settings(db, form):
    try:
        seats = integer(form.get("seats", ""), 1, 300)
        max_party = integer(form.get("max_party", ""), 1, min(20, seats))
    except ValueError:
        raise ValueError("Enter 1–300 seats and a maximum party size no greater than 20 or the seat capacity.") from None
    db.execute("UPDATE booking_settings SET seats = ?, max_party = ?, enabled = ? WHERE id = 1",
               (seats, max_party, form.get("enabled") == "1"))


def change_status(db, form):
    row = db.execute("SELECT id, status FROM bookings WHERE reference = ?", (form.get("reference", ""),)).fetchone()
    status = form.get("status", "")
    if not row or status not in TRANSITIONS[row["status"]]:
        raise ValueError("The booking status has changed. Reload the page.")
    db.execute("UPDATE bookings SET status = ? WHERE id = ?", (status, row["id"]))


def display_time(value):
    return value[11:16]


def display_date(value):
    return date.fromisoformat(value[:10]).strftime("%d-%m-%Y")


def booking_view(db, fields, message=""):
    config, instant = settings(db), now()
    first, last = day_bounds(instant)
    service = operations.settings(db)
    try:
        guests = integer(fields.get("guests", str(min(2, config["max_party"]))), 1, config["max_party"])
        day = date.fromisoformat(fields.get("date", first.isoformat()))
        if not first <= day <= last:
            raise ValueError
    except ValueError:
        guests, day = min(2, config["max_party"]), first
        message = message or "Choose a valid date and party size."
    slots = open_times(db, day, guests, instant, service, config)
    if "date" not in fields and config["enabled"]:
        while not slots and day < last:
            day += timedelta(days=1)
            slots = open_times(db, day, guests, instant, service, config)
        if not slots:
            day = first
    error = f'<p role="alert" class="error">{escape(message)}</p>' if message else ""
    guest_options = "".join(
        f'<option value="{number}"{" selected" if number == guests else ""}>{number}</option>'
        for number in range(1, config["max_party"] + 1)
    )
    lookup = f"""<form class="booking-lookup" method="get" action="/book">
      <div class="booking-fields">
        <label>Date<input name="date" type="date" min="{first}" max="{last}" value="{day}" required></label>
        <label><span id="party-label">Guests</span><select name="guests" aria-labelledby="party-label">{guest_options}</select></label>
      </div>
      <button type="submit" class="secondary">See available times</button>
    </form>"""
    if not config["enabled"]:
        lookup = ""
        step = '<p class="field-help">Online table bookings are paused.</p>'
    elif not slots:
        step = '<p class="confirmation" role="status">No tables are available for this date and party size. Try another date.</p>'
    else:
        slot_options = "".join(f'<option value="{slot}">{display_time(slot)}</option>' for slot in slots)
        key = fields.get("request_id", "")
        key = key if identifier(key, 32) else secrets.token_hex(16)
        name = escape(fields.get("name", ""), quote=True)
        phone = escape(fields.get("phone", ""), quote=True)
        step = f"""<form id="book-table-form" method="post" action="/book">
          <input type="hidden" name="date" value="{day}">
          <input type="hidden" name="guests" value="{guests}">
          <input type="hidden" name="request_id" value="{key}">
          <div class="booking-selection"><span><strong>{display_date(day.isoformat())}</strong></span>
            <span class="booking-guest-count"><span>Guests</span> <strong>{guests}</strong></span></div>
          <label><span id="table-time-label">Table time</span><select name="time" aria-labelledby="table-time-label" required aria-describedby="booking-time-help"><option value="">Choose a time</option>{slot_options}</select></label>
          <p id="booking-time-help" class="field-help">Vietnam local time · 90-minute table booking</p>
          <label>Name<input name="name" autocomplete="name" maxlength="80" value="{name}" required></label>
          <label>Phone<input name="phone" type="tel" inputmode="tel" autocomplete="tel" maxlength="30" value="{phone}" required></label>
          <button>Confirm booking</button>
        </form>"""
    return f"""<section class="panel login booking-panel">
      <h1>Book a table</h1>
      <p>Choose a date and party size, then book an available table time.</p>
      {lookup}{error}{step}
    </section>"""


def confirmation_view(row, restaurant_location):
    status = row["status"]
    heading = "Booking confirmed" if status == "confirmed" else "Booking details"
    return f"""<section class="panel login booking-panel">
      <h1>{heading}</h1>
      <dl class="order-summary">
        <div><dt>Booking reference</dt><dd>#{row["reference"]}</dd></div>
        <div><dt>Booking status</dt><dd><span class="pill">{STATES[status]}</span></dd></div>
        <div><dt>Date</dt><dd>{display_date(row["starts_at"])}</dd></div>
        <div><dt>Table time</dt><dd>{display_time(row["starts_at"])} <small>Vietnam local time</small></dd></div>
        <div><dt>Guests</dt><dd>{row["guests"]}</dd></div>
      </dl>
      {restaurant_location}
      <p>Save this link to check your booking status later.</p>
      <div class="receipt-actions"><a class="button" href="{private_url(row["token"])}">Refresh booking status</a>
        <a href="/">Back to menu</a></div>
    </section>"""


def management_view(db, csrf, query, error=""):
    config = settings(db)
    day = query.get("date", "")
    if day:
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError:
            day = ""
    selected = query.get("filter", "active")
    filters = {"active": "Active bookings", "all": "All bookings", **STATES}
    if selected not in filters:
        selected = "active"
    clauses, params = [], []
    if day:
        clauses.append("starts_at >= ? AND starts_at <= ?")
        params.extend([day, day + "T23:59:59"])
    if selected in STATES:
        clauses.append("status = ?")
        params.append(selected)
    elif selected == "active":
        clauses.append("status IN ('confirmed', 'seated')")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = db.execute(
        "SELECT * FROM bookings" + where + " ORDER BY starts_at < ?, starts_at, id", (*params, now().isoformat())
    ).fetchall()
    option_tags = "".join(
        f'<option value="{value}"{" selected" if value == selected else ""}>{label}</option>'
        for value, label in filters.items()
    )
    token = f'<input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">'
    preserved_filter = f'<input type="hidden" name="date" value="{day}"><input type="hidden" name="filter" value="{selected}">'
    cards = []
    for row in rows:
        state = row["status"]
        actions = "".join(f'<button class="secondary" name="status" value="{value}">{label}</button>'
                          for value, label in TRANSITIONS[state].items())
        form = (f'<form method="post" action="/admin/bookings/status">{token}{preserved_filter}'
                f'<input type="hidden" name="reference" value="{row["reference"]}">{actions}</form>') if actions else ""
        cards.append(f"""<article class="panel order booking-card" data-booking="{row["reference"]}">
          <header><h3>#{row["reference"]}</h3><span class="pill">{STATES[state]}</span></header>
          <p><strong>{display_date(row["starts_at"])} · {display_time(row["starts_at"])}</strong></p>
          <p><span>Guests</span> <strong>{row["guests"]}</strong></p>
          <p><span data-user-content>{escape(row["name"])}</span> · <a href="tel:{escape(row["phone"], quote=True)}" data-user-content>{escape(row["phone"])}</a></p>
          {form}
        </article>""")
    content = "".join(cards) or "<p>No bookings match.</p>"
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    saved = '<p class="confirmation" role="status">Changes saved.</p>' if query.get("saved") == "1" else ""
    checked = " checked" if config["enabled"] else ""
    return f"""<section class="bookings-admin">
      <div class="staff-heading"><h1>Table bookings</h1><a href="/admin">Admin overview</a></div>
      <p class="field-help">Vietnam local time</p>{alert}{saved}
      <form class="booking-admin-filter" method="get" action="/admin/bookings">
        <div class="booking-fields">
          <label>Date<input type="date" name="date" value="{day}"></label>
          <label><span id="booking-status-label">Booking status</span><select name="filter" aria-labelledby="booking-status-label">{option_tags}</select></label>
        </div>
        <button type="submit" class="secondary">Apply filters</button>
      </form>
      <div class="order-grid" id="booking-grid">{content}</div>
      <section class="panel availability" id="booking-settings">
        <h2>Booking settings</h2>
        <p class="field-help">Table times follow regular and special opening hours. Each reservation lasts 90 minutes.</p>
        <form method="post" action="/admin/bookings/settings">{token}
          <label class="admin-check"><input type="checkbox" name="enabled" value="1"{checked}> Accept online table bookings</label>
          <div class="booking-fields">
            <label>Dining seats<input type="number" name="seats" min="1" max="300" value="{config["seats"]}" required></label>
            <label>Maximum party size<input type="number" name="max_party" min="1" max="20" value="{config["max_party"]}" required></label>
          </div>
          <button>Save booking settings</button>
        </form>
      </section>
    </section>"""

