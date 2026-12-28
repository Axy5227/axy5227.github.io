"""Table reservation storage, capacity and views."""

from datetime import date, datetime, timedelta
from hashlib import sha256
from html import escape
from urllib.parse import urlencode
import random
import re
import secrets

import booking_filters
import booking_floor
import location
import migrations
import operations
from storage import INTEGRITY_ERRORS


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
        INSERT INTO booking_settings (id, seats, max_party, enabled) VALUES (1, 88, 9, 1) ON CONFLICT DO NOTHING;
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY,
            reference TEXT NOT NULL UNIQUE, token TEXT NOT NULL UNIQUE,
            request_id TEXT NOT NULL UNIQUE, starts_at TEXT NOT NULL, ends_at TEXT NOT NULL,
            guests INTEGER NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'confirmed'
        );
        CREATE INDEX IF NOT EXISTS bookings_by_time ON bookings(starts_at);
    """)
    columns = db.columns("bookings")
    if "is_demo" not in columns:
        db.execute("ALTER TABLE bookings ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")
    if "note" not in columns:
        # Allergies and requests the guest writes when booking.
        db.execute("ALTER TABLE bookings ADD COLUMN note TEXT NOT NULL DEFAULT ''")
    # Each table of a booking is its own row. The start and end are copied from
    # the booking so Postgres itself can refuse two active bookings at one table.
    moment = "TIMESTAMPTZ" if db.postgres else "TEXT"
    db.execute(f"""CREATE TABLE IF NOT EXISTS booking_tables (
                       booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
                       table_no INTEGER NOT NULL CHECK (table_no BETWEEN 1 AND 99),
                       starts_at {moment} NOT NULL, ends_at {moment} NOT NULL,
                       active INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (booking_id, table_no))""")
    db.execute("CREATE INDEX IF NOT EXISTS booking_tables_by_table ON booking_tables(table_no, starts_at)")
    if "table_numbers" in columns:
        move_table_numbers(db)
    if "legacy_table_numbers" in columns:
        # Kept as a backup while booking_tables was new; booking_tables is now the only source.
        drop_column(db, "legacy_table_numbers")
    create_details_view(db)
    migrations.add_constraint(db, "booking_tables", "booking_tables_no_double_booking", """EXCLUDE USING gist (
        int4range(table_no::int, table_no::int, '[]') WITH &&, tstzrange(starts_at, ends_at) WITH &&) WHERE (active = 1)""")
    if "floor_layout" not in db.columns("booking_settings"):
        move_to_larger_room(db)
    if migrations.once(db, "2026-12-demo-booking-notes"):
        rows = db.execute("SELECT id, request_id FROM bookings WHERE is_demo = 1 AND note = ''").fetchall()
        db.executemany("UPDATE bookings SET note = ? WHERE id = ?",
                       [(demo_note(row["request_id"]), row["id"]) for row in rows if demo_note(row["request_id"])])
    if migrations.once(db, "2026-12-parties-of-nine"):
        # Online bookings take up to 9 guests; larger groups call the restaurant.
        db.execute("UPDATE booking_settings SET max_party = 9 WHERE max_party = 8")


ACTIVE = ("confirmed", "seated")


def move_table_numbers(db):
    """Copy the old comma-separated table_numbers into booking_tables, once, then drop the column."""
    if migrations.once(db, "2026-12-booking-tables"):
        rows = db.execute("SELECT id, starts_at, ends_at, status, table_numbers FROM bookings").fetchall()
        db.executemany("""INSERT INTO booking_tables (booking_id, table_no, starts_at, ends_at, active)
                          VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                       [(row["id"], int(number), row["starts_at"], row["ends_at"], row["status"] in ACTIVE)
                        for row in rows for number in row["table_numbers"].split(",") if number.strip()])
    drop_column(db, "table_numbers")


def drop_column(db, column):
    """Drop an old bookings column. booking_details selects b.*, so it goes first and is made again after."""
    db.execute("DROP VIEW IF EXISTS booking_details")
    db.execute(f"ALTER TABLE bookings DROP COLUMN {column}")


def create_details_view(db):
    """booking_details is bookings with its tables as "3,4", as the views and floor plan read them."""
    tables = ("string_agg(t.table_no::text, ',' ORDER BY t.table_no)" if db.postgres
              else "group_concat(t.table_no, ',' ORDER BY t.table_no)")
    db.execute("DROP VIEW IF EXISTS booking_details")
    db.execute(f"""CREATE VIEW booking_details AS SELECT b.*, COALESCE((SELECT {tables} FROM booking_tables t
                   WHERE t.booking_id = b.id), '') AS table_numbers FROM bookings b""")


def set_tables(db, booking_id, tables):
    """Give a booking these tables. On Postgres an overlapping active booking raises an error."""
    row = db.execute("SELECT starts_at, ends_at, status FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    db.execute("DELETE FROM booking_tables WHERE booking_id = ?", (booking_id,))
    db.executemany("INSERT INTO booking_tables (booking_id, table_no, starts_at, ends_at, active) VALUES (?, ?, ?, ?, ?)",
                   [(booking_id, int(table), row["starts_at"], row["ends_at"], row["status"] in ACTIVE)
                    for table in tables])


def sync_active(db):
    """Free the tables of bookings that are no longer confirmed or seated."""
    db.execute("""UPDATE booking_tables SET active = 0 WHERE active = 1 AND booking_id IN
                  (SELECT id FROM bookings WHERE status NOT IN ('confirmed', 'seated'))""")


def move_to_larger_room(db):
    """Open the 25-table dining room and seat upcoming bookings at its tables."""
    db.execute("ALTER TABLE booking_settings ADD COLUMN floor_layout INTEGER NOT NULL DEFAULT 2")
    db.execute("UPDATE booking_settings SET seats = ? WHERE seats >= ?",
               (booking_floor.CAPACITY, booking_floor.OLD_CAPACITY))
    rows = db.execute("""SELECT * FROM booking_details WHERE ends_at > ? AND status IN ('confirmed', 'seated')
                         ORDER BY starts_at, id""", (now().isoformat(),)).fetchall()
    for row in rows:
        set_tables(db, row["id"], ())
    placed = []
    for row in rows:
        tables = booking_floor.allocate(placed, row["starts_at"], row["ends_at"], row["guests"], booking_floor.CAPACITY)
        numbers = ",".join(map(str, tables))
        set_tables(db, row["id"], tables)
        if tables:
            placed.append(dict(row, table_numbers=numbers))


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
    arrivals = service_times(day, service)
    if not arrivals:
        return []
    active = booking_floor.active_between(db, arrivals[0], arrivals[-1] + VISIT)
    return [start.isoformat() for start in arrivals if start >= instant + LEAD
            and booking_floor.allocate(active, start.isoformat(), (start + VISIT).isoformat(), guests, config["seats"])]


def service_times(day, service):
    midnight = datetime.combine(day, datetime.min.time(), operations.LOCAL_ZONE)
    hours = operations.hours_for(service, midnight)
    if not hours:
        return []
    opening, closing = (int(value[:2]) * 60 + int(value[3:]) for value in hours)
    return [midnight + timedelta(minutes=minute)
            for minute in range(((opening + 29) // 30) * 30, closing - 90 + 1, 30)]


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
    note = " ".join(form.get("note", "").split())
    if len(note) > NOTE_LENGTH:
        return None, "Keep allergies and requests to 300 characters.", 400
    if (not 1 <= len(name) <= 80 or len(phone) > 30 or any(c not in "0123456789+ ()-" for c in phone)
            or not 7 <= sum(c.isdigit() for c in phone) <= 15):
        return None, "Enter your name and a valid phone number.", 400
    slot = form.get("time", "")
    if slot not in open_times(db, day, guests, instant, operations.settings(db), config):
        return None, "This table time is no longer available. Choose another time.", 409
    start = datetime.fromisoformat(slot)
    end = start + VISIT
    tables = booking_floor.allocate(booking_floor.active_between(db, start, end), slot, end.isoformat(),
                                    guests, config["seats"])
    if not tables:
        return None, "This table time is no longer available. Choose another time.", 409
    try:
        with db.savepoint():
            token = insert_booking(db, key, start, guests, name, phone, tables, note=note)
    except INTEGRITY_ERRORS:
        # Another guest took the table at the same moment; the database refused the second booking.
        return None, "This table time is no longer available. Choose another time.", 409
    return token, "", 303


def insert_booking(db, key, start, guests, name, phone, tables, status="confirmed", demo=False, note=""):
    token = secrets.token_hex(24)
    db.execute("""INSERT INTO bookings
                  (reference, token, request_id, starts_at, ends_at, guests, name, phone, status, is_demo, note)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (secrets.token_hex(5).upper(), token, key, start.isoformat(), (start + VISIT).isoformat(),
                guests, name, phone, status, demo, note))
    booking = db.execute("SELECT id FROM bookings WHERE token = ?", (token,)).fetchone()
    set_tables(db, booking["id"], tables)
    return token


NOTE_LENGTH = 300
DEMO_NOTES = ("Nut allergy", "Gluten-free, coeliac", "Birthday, candle on the dessert please", "High chair for a toddler",
              "Lactose intolerant", "Window table if possible", "Shellfish allergy", "Wheelchair access")


def demo_note(key):
    """About one in seven demo bookings carries a note, always the same one for a booking."""
    number = int(sha256(f"booking-note:{key}".encode()).hexdigest()[:8], 16)
    return DEMO_NOTES[number // 7 % len(DEMO_NOTES)] if number % 7 == 0 else ""


DEMO_PAST_DAYS = 3
DEMO_FUTURE_DAYS = 14
DEMO_FREE_SEATS = 12
DEMO_NAMES = (
    "Minh Anh", "Bảo Ngọc", "Gia Huy", "Thanh Hà", "An Nhiên", "Quang Phúc", "Khánh Linh", "Hoàng Nam",
    "Thu Trang", "Đức Anh", "Mai Phương", "Tuấn Kiệt", "Ngọc Hân", "Văn Long", "Hải Yến", "Phương Thảo",
    "Trung Hiếu", "Lan Chi", "Mads Nielsen", "Sofie Hansen", "Emma Larsen", "Lucas Berg", "Ida Holm",
    "Oliver Smith", "Chloé Martin", "Jonas Weber", "Yuki Tanaka", "Ji-woo Kim", "Sarah Johnson", "Marco Rossi",
    "Thùy Dung", "Nhật Minh", "Bích Ngọc", "Công Vinh", "Freja Kristensen", "Noah Andersen", "Lea Schmidt",
    "Hugo Laurent", "Priya Patel", "Daniel Wong",
)
PARTY_SIZES = ((2, 44), (3, 12), (4, 24), (5, 6), (6, 8), (7, 2), (8, 4))


def demo_demand(minute, weekend):
    if 11 * 60 + 30 <= minute <= 13 * 60:
        demand = 1.4
    elif 17 * 60 + 30 <= minute <= 20 * 60:
        demand = 2.4
    elif minute >= 20 * 60 + 30:
        demand = .8
    else:
        demand = .45
    return demand * 3.4 * (1.3 if weekend else 1)


def demo_plan(day, service, max_party):
    """Return the same busy-restaurant reservations for a day every time."""
    rng = random.Random(f"nordic-napels-bookings:{day.isoformat()}")
    sizes, weights = zip(*PARTY_SIZES)
    names = rng.sample(DEMO_NAMES, len(DEMO_NAMES))
    plan = []
    for start in service_times(day, service):
        demand = demo_demand(start.hour * 60 + start.minute, day.weekday() >= 4)
        for _ in range(int(demand) + (rng.random() < demand % 1)):
            guests = min(rng.choices(sizes, weights)[0], max_party)
            plan.append((start, guests, names[len(plan) % len(names)], rng.random()))
    return plan


def demo_status(start, end, instant, chance):
    if end <= instant:
        return "no_show" if chance < .05 else "cancelled" if chance < .12 else "completed"
    if start <= instant:
        return "seated"
    return "cancelled" if chance < .06 else "confirmed"


def refresh_demo(db):
    """Keep realistic reservations from a few days ago until two weeks ahead.

    Each reservation has a fixed key, so repeated calls add nothing twice.
    Some seats stay free for guests who book online.
    """
    instant = now()
    service, config = operations.settings(db), settings(db)
    db.execute("""UPDATE bookings SET status = 'completed' WHERE is_demo = 1
                  AND status IN ('confirmed', 'seated') AND ends_at <= ?""", (instant.isoformat(),))
    db.execute("""UPDATE bookings SET status = 'seated' WHERE is_demo = 1
                  AND status = 'confirmed' AND starts_at <= ?""", (instant.isoformat(),))
    sync_active(db)
    first = instant.date() - timedelta(days=DEMO_PAST_DAYS)
    window = [first + timedelta(days=offset) for offset in range(DEMO_PAST_DAYS + DEMO_FUTURE_DAYS + 1)]
    low = datetime.combine(window[0], datetime.min.time(), operations.LOCAL_ZONE).isoformat()
    high = datetime.combine(window[-1] + timedelta(days=1), datetime.min.time(), operations.LOCAL_ZONE).isoformat()
    plans = {day: demo_plan(day, service, config["max_party"]) for day in window}
    keys = {sha256(f"booking-demo-v3:{day}:{index}".encode()).hexdigest()[:32]
            for day, plan in plans.items() for index in range(len(plan))}
    rows = db.execute("SELECT * FROM booking_details WHERE starts_at >= ? AND starts_at < ?", (low, high)).fetchall()
    stale = [row["id"] for row in rows if row["is_demo"] and row["request_id"] not in keys]
    db.executemany("DELETE FROM bookings WHERE id = ?", [(number,) for number in stale])
    existing = {row["request_id"] for row in rows}
    placed = [dict(row) for row in rows if row["table_numbers"] and row["id"] not in stale
              and (row["is_demo"] or row["status"] in ("confirmed", "seated", "completed"))]
    seat_limit = max(2, min(config["seats"], booking_floor.CAPACITY) - DEMO_FREE_SEATS)
    values = []
    for day, plan in plans.items():
        for index, (start, guests, name, chance) in enumerate(plan):
            key = sha256(f"booking-demo-v3:{day}:{index}".encode()).hexdigest()[:32]
            if key in existing:
                continue
            end = start + VISIT
            tables = booking_floor.allocate(placed, start.isoformat(), end.isoformat(), guests, seat_limit)
            # A host would not seat a couple at the eight-person table.
            if not tables or sum(booking_floor.SEATS[table] for table in tables) - guests > 2:
                continue
            placed.append({"starts_at": start.isoformat(), "ends_at": end.isoformat(),
                           "guests": guests, "table_numbers": ",".join(map(str, tables))})
            values.append(((secrets.token_hex(5).upper(), secrets.token_hex(24), key, start.isoformat(),
                            end.isoformat(), guests, name, "", demo_status(start, end, instant, chance), 1,
                            demo_note(key)), tables))
    db.executemany("""INSERT INTO bookings
                      (reference, token, request_id, starts_at, ends_at, guests, name, phone, status, is_demo, note)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (request_id) DO NOTHING""",
                   [row for row, _ in values])
    if values:
        ids = {row["request_id"]: row["id"] for row in db.execute(
            "SELECT id, request_id FROM bookings WHERE starts_at >= ? AND starts_at < ?", (low, high))}
        statuses = {row[2]: row[8] for row, _ in values}
        db.executemany("""INSERT INTO booking_tables (booking_id, table_no, starts_at, ends_at, active)
                          VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                       [(ids[row[2]], table, row[3], row[4], statuses[row[2]] in ACTIVE)
                        for row, tables in values for table in tables])
    return len(values)


def change_settings(db, form):
    try:
        seats = integer(form.get("seats", ""), 1, booking_floor.CAPACITY)
        max_party = integer(form.get("max_party", ""), 1, min(20, seats))
    except ValueError:
        raise ValueError("Enter 1–88 seats and a maximum party size no greater than 20 or the seat capacity.") from None
    db.execute("UPDATE booking_settings SET seats = ?, max_party = ?, enabled = ? WHERE id = 1",
               (seats, max_party, form.get("enabled") == "1"))


def change_status(db, form):
    row = db.execute("SELECT id, status FROM bookings WHERE reference = ?", (form.get("reference", ""),)).fetchone()
    status = form.get("status", "")
    if not row or status not in TRANSITIONS[row["status"]]:
        raise ValueError("The booking status has changed. Reload the page.")
    db.execute("UPDATE bookings SET status = ? WHERE id = ?", (status, row["id"]))
    sync_active(db)


def movable_booking(db, reference, instant):
    return db.execute("""SELECT * FROM booking_details WHERE reference = ? AND ends_at > ?
                         AND status IN ('confirmed', 'seated')""", (reference, instant.isoformat())).fetchone()


def move_booking(db, form):
    booking = movable_booking(db, form.get("reference", ""), now())
    if not booking or booking["table_numbers"] != form.get("assigned", ""):
        raise ValueError("This booking changed. Select it again before moving it.")
    targets = booking_floor.move_targets(db, booking)
    requested = form.get("tables", "")
    selected = next((group for group, _ in targets.values() if group and ",".join(map(str, group)) == requested), ())
    if not selected:
        raise ValueError("This table choice is unavailable for the full booking. Choose another table.")
    try:
        with db.savepoint():
            set_tables(db, booking["id"], selected)
    except INTEGRITY_ERRORS:
        raise ValueError("This table choice is unavailable for the full booking. Choose another table.") from None


def display_time(value):
    return value[11:16]


def display_date(value):
    return date.fromisoformat(value[:10]).strftime("%d-%m-%Y")


def large_party_help(db, max_party):
    """Tell larger groups to call, with the restaurant's number when it is set."""
    phone = location.load(db)["phone"]
    call = (f' <a href="tel:{escape(location.dial(phone), quote=True)}">{escape(phone)}</a>' if phone else "")
    return (f'<p class="field-help" id="large-party-help"><span>For {max_party + 1} or more guests, '
            f'please call the restaurant.</span>{call} '
            '<a href="/events">Or ask for an event offer</a></p>')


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
        <label><span id="party-label">Guests</span><select name="guests" aria-labelledby="party-label" aria-describedby="large-party-help">{guest_options}</select></label>
      </div>
      {large_party_help(db, config["max_party"])}
      <button type="submit" class="secondary">See available times</button>
    </form>"""
    if not config["enabled"]:
        lookup = ""
        step = '<p class="field-help">Online table bookings are paused.</p>'
    elif not slots:
        step = '<p class="confirmation" role="status">No tables are available for this date and party size. Try another date.</p>'
    else:
        # After an error, such as a wrong phone number, the guest keeps the chosen time.
        chosen = fields.get("time", "")
        slot_options = "".join(f'<option value="{slot}"{" selected" if slot == chosen else ""}>{display_time(slot)}</option>'
                               for slot in slots)
        key = fields.get("request_id", "")
        key = key if identifier(key, 32) else secrets.token_hex(16)
        name = escape(fields.get("name", ""), quote=True)
        phone = escape(fields.get("phone", ""), quote=True)
        note = escape(fields.get("note", ""))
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
          <label><span>Allergies or requests</span> <span class="optional">(optional)</span><textarea name="note" rows="2" maxlength="300" aria-describedby="booking-note-help" data-user-content>{note}</textarea></label>
          <p id="booking-note-help" class="field-help">Tell us about allergies, a high chair or a celebration.</p>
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
    note = (f'<div><dt>Allergies or requests</dt><dd data-user-content>{escape(row["note"])}</dd></div>'
            if row["note"] else "")
    return f"""<section class="panel login booking-panel">
      <h1>{heading}</h1>
      <dl class="order-summary">
        <div><dt>Booking reference</dt><dd>#{row["reference"]}</dd></div>
        <div><dt>Booking status</dt><dd><span class="pill">{STATES[status]}</span></dd></div>
        <div><dt>Date</dt><dd>{display_date(row["starts_at"])}</dd></div>
        <div><dt>Table time</dt><dd>{display_time(row["starts_at"])} <small>Vietnam local time</small></dd></div>
        <div><dt>Guests</dt><dd>{row["guests"]}</dd></div>{note}
      </dl>
      {restaurant_location}
      <p>Save this link to check your booking status later.</p>
      <div class="receipt-actions"><a class="button" href="{private_url(row["token"])}">Refresh booking status</a>
        <a href="/">Back to menu</a></div>
    </section>"""


def management_view(db, csrf, query, error=""):
    config = settings(db)
    instant = now()
    today = instant.date()
    if query.get("reset") == "1":
        query = {key: query[key] for key in ("date", "time") if key in query}
    filters, floor_day = booking_filters.parse(query, today, booking_floor.TABLES)
    first_day, after_day = booking_filters.days(filters, floor_day)
    list_start = datetime.combine(first_day, datetime.min.time(), operations.LOCAL_ZONE)
    list_end = datetime.combine(after_day, datetime.min.time(), operations.LOCAL_ZONE)
    candidates = db.execute("SELECT * FROM booking_details WHERE starts_at >= ? AND starts_at < ? ORDER BY starts_at, id",
                            (list_start.isoformat(), list_end.isoformat())).fetchall()
    rows = [row for row in candidates if booking_filters.matches(row, filters, instant)]
    token = f'<input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">'
    clock = query.get("time", "")
    service = operations.settings(db)
    if operations.CLOCK.fullmatch(clock):
        selected_time = datetime.combine(floor_day, datetime.strptime(clock, "%H:%M").time(), operations.LOCAL_ZONE)
    else:
        arrivals = service_times(floor_day, service)
        selected_time = instant.replace(second=0, microsecond=0)
        if filters["from"]:
            # A time range moves the floor plan to the start of that range.
            selected_time = datetime.combine(floor_day, datetime.strptime(filters["from"], "%H:%M").time(),
                                             operations.LOCAL_ZONE)
        elif arrivals and (floor_day != instant.date() or selected_time < arrivals[0]):
            selected_time = arrivals[0]
        elif floor_day != instant.date():
            selected_time = datetime.combine(floor_day, datetime.min.time(), operations.LOCAL_ZONE).replace(hour=18)
    clock = selected_time.strftime("%H:%M")
    hours = operations.hours_for(service, selected_time)
    map_rows = booking_floor.active_between(db, selected_time, selected_time + timedelta(minutes=1))
    day_start = datetime.combine(floor_day, datetime.min.time(), operations.LOCAL_ZONE)
    day_rows = db.execute("""SELECT starts_at, guests, status FROM bookings WHERE starts_at >= ? AND starts_at < ?
                             AND status IN ('confirmed', 'seated', 'completed')""",
                          (day_start.isoformat(), (day_start + timedelta(days=1)).isoformat())).fetchall()
    upcoming = [row for row in booking_floor.active_between(db, selected_time, day_start + timedelta(days=1))
                if row["starts_at"] > selected_time.isoformat()]
    floor_query = booking_filters.link_query(filters, floor_day, clock)
    floor_url = "/admin/bookings?" + urlencode(floor_query) + "#booking-floor"

    def move_url(reference, at=None):
        query = floor_query | {"move": reference}
        if at:
            query.update(date=at[:10], time=display_time(at))
            if filters["period"] in ("today", "tomorrow"):
                query.pop("period", None)
        return escape("/admin/bookings?" + urlencode(query) + "#booking-floor", quote=True)

    choice = query.get("move", "")
    booking = movable_booking(db, choice, instant) if choice and choice != "select" else None
    selection_mode = choice == "select"
    if choice and not selection_mode and not booking:
        error = error or "This booking changed. Select it again before moving it."
        selection_mode = True
    links = ({row["reference"]: "/admin/bookings?" + urlencode(floor_query | {"move": row["reference"]}) + "#booking-floor"
              for row in map_rows if row["ends_at"] > instant.isoformat()} if selection_mode else None)
    targets = booking_floor.move_targets(db, booking) if booking else None
    drag_bookings = {}
    if not choice:
        for row in map_rows:
            if row["table_numbers"] and row["starts_at"] <= selected_time.isoformat() < row["ends_at"] and row["ends_at"] > instant.isoformat():
                ref = row["reference"]
                drag_bookings[ref] = (move_url(ref), booking_floor.move_targets(db, row))
    occupied = {int(table): row for row in map_rows if row["starts_at"] <= selected_time.isoformat() < row["ends_at"]
                for table in row["table_numbers"].split(",") if table}
    # While a booking is being moved every table must stay usable, so the filters only dim the plan otherwise.
    dimmed = set() if choice else booking_filters.dimmed_tables(booking_floor.TABLES, occupied, filters, instant)
    plan = booking_floor.view(map_rows, selected_time, {row["reference"] for row in rows},
                              bool(hours and hours[0] <= clock < hours[1]), move_links=links, targets=targets,
                              drag_bookings=drag_bookings, upcoming=upcoming, dimmed=dimmed)
    if drag_bookings:
        plan += (f'<form id="floor-drag-form" method="post" action="/admin/bookings/move#booking-floor" hidden>{token}'
                 f'{booking_filters.hidden_fields(filters, floor_day, clock)}'
                 '<input type="hidden" name="reference"><input type="hidden" name="assigned">'
                 '<input type="hidden" name="tables"></form><script src="/booking-drag.js" defer></script>')
    move_tools = f'<a class="button secondary" href="{move_url("select")}">Move a booking</a>'
    move_help = ('<p class="field-help" id="floor-drag-status" role="status">'
                 'Drag a booking using its handle.</p>') if drag_bookings else ""
    if choice:
        move_tools = f'<a class="button secondary" href="{escape(floor_url, quote=True)}">Cancel move</a>'
        if booking:
            info = (f'<p class="floor-move-info"><strong>#{booking["reference"]}</strong> · '
                    f'<span>Guests</span> <strong>{booking["guests"]}</strong> · '
                    f'{display_time(booking["starts_at"])}–{display_time(booking["ends_at"])}</p>')
            no_choices = not any(group for group, _ in targets.values())
            hint = ("No tables are available for the full reservation." if no_choices
                    else "Choose a highlighted table. Availability is checked for the full reservation.")
            move_help = info + f'<p class="field-help">{hint}</p>'
            hidden = booking_filters.hidden_fields(filters, floor_day, clock) + "".join(
                f'<input type="hidden" name="{key}" value="{escape(value, quote=True)}">'
                for key, value in {"reference": booking["reference"], "assigned": booking["table_numbers"]}.items())
            plan = f'<form method="post" action="/admin/bookings/move">{token}{hidden}{plan}</form>'
        else:
            move_help = '<p class="field-help">Select a reserved or seated table to choose a booking.</p>'

    def day_link(target):
        period = "day" if filters["period"] in ("today", "tomorrow") else filters["period"]
        return escape("/admin/bookings?" + urlencode(booking_filters.link_query(
            filters | {"period": period}, target, clock)), quote=True)

    step = timedelta(days=7 if filters["period"] == "week" else 1)
    previous, following = ("Previous week", "Next week") if filters["period"] == "week" else ("Previous day", "Next day")
    day_nav = f"""<nav class="booking-days" aria-label="Choose day">
        <a class="button secondary" href="{day_link(floor_day - step)}" rel="prev"><span aria-hidden="true">‹</span> <span>{previous}</span></a>
        <a class="button secondary"{' aria-current="date"' if floor_day == today else ''} href="{day_link(today)}">Today</a>
        <a class="button secondary" href="{day_link(floor_day + step)}" rel="next"><span>{following}</span> <span aria-hidden="true">›</span></a>
      </nav>"""
    preserved_filter = booking_filters.hidden_fields(filters, floor_day, clock)
    cards = []
    for row in rows:
        state = row["status"]
        actions = "".join(f'<button class="secondary" name="status" value="{value}">{label}</button>'
                          for value, label in TRANSITIONS[state].items())
        form = (f'<form method="post" action="/admin/bookings/status">{token}{preserved_filter}'
                f'<input type="hidden" name="reference" value="{row["reference"]}">{actions}</form>') if actions else ""
        tables = ", ".join(number.zfill(2) for number in row["table_numbers"].split(",") if number)
        assignment = f'<p><span>Tables</span> <strong>{tables}</strong></p>' if tables else '<p>Table not assigned</p>'
        contact = (f' · <a href="tel:{escape(row["phone"], quote=True)}" data-user-content>'
                   f'{escape(row["phone"])}</a>') if row["phone"] else ""
        note = (f'<p class="booking-note"><strong>Allergies or requests</strong> '
                f'<span data-user-content>{escape(row["note"])}</span></p>') if row["note"] else ""
        movable = state in {"confirmed", "seated"} and row["ends_at"] > instant.isoformat()
        link = (f'<p><a href="{move_url(row["reference"], row["starts_at"])}">Move on floor plan</a></p>'
                if movable else "")
        cards.append(f"""<article class="panel order booking-card" data-booking="{row["reference"]}" id="booking-{row["reference"]}">
          <header><h3>#{row["reference"]}</h3><span class="pill">{booking_filters.STATUSES[state]}</span></header>
          <p><strong>{display_date(row["starts_at"])} · {display_time(row["starts_at"])}</strong></p>
          <p><span>Guests</span> <strong>{row["guests"]}</strong></p>
          {assignment}<p><span data-user-content>{escape(row["name"])}</span>{contact}</p>{note}
          {form}{link}
        </article>""")
    content = "".join(cards) or "<p>No bookings match.</p>"
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    saved = '<p class="confirmation" role="status">Changes saved.</p>' if query.get("saved") == "1" else ""
    floor_notice = '<p class="confirmation" role="status">Booking moved.</p>' if query.get("moved") == "1" else ""
    if choice and alert:
        floor_notice, alert = alert, ""
    filtered = ('<p class="field-help floor-filtered">Tables the filters leave out are faded.</p>'
                if dimmed else "")
    shown_days = (f'{display_date(first_day.isoformat())} – {display_date((after_day - timedelta(days=1)).isoformat())}'
                  if after_day - first_day > timedelta(days=1) else display_date(first_day.isoformat()))
    checked = " checked" if config["enabled"] else ""
    return f"""<section class="bookings-admin">
      <div class="staff-heading booking-heading"><h1>Table bookings</h1></div>
      <p class="field-help">Vietnam local time</p>{alert}{saved}
      {booking_filters.bar(filters, floor_day, clock, booking_floor.TABLES)}
      {day_nav}
      <section class="panel booking-floor" id="booking-floor" aria-labelledby="floor-title">
        <div class="floor-heading"><h2 id="floor-title">Dining room floor plan</h2>{move_tools}</div>
        <p class="field-help"><span>Table status at the selected time</span> · <strong>{display_date(floor_day.isoformat())} · {clock}</strong></p>
        <dl class="floor-summary">
          <div><dt>Bookings this day</dt><dd>{len(day_rows)}</dd></div>
          <div><dt>Guests this day</dt><dd>{sum(row["guests"] for row in day_rows)}</dd></div>
          <div><dt>Guests at this time</dt><dd>{sum(row["guests"] for row in map_rows if row["starts_at"] <= selected_time.isoformat() < row["ends_at"])}<small> / {min(config["seats"], booking_floor.CAPACITY)}</small></dd></div>
        </dl>
        {floor_notice}{move_help}{filtered}{plan}
      </section>
      <div class="booking-list-heading"><h2 class="booking-list-title">Reservations</h2>
        <p><strong>{shown_days}</strong> · {len(rows)} <span>shown</span></p></div>
      <div class="order-grid" id="booking-grid">{content}</div>
      <section class="panel availability" id="booking-settings">
        <h2>Booking settings</h2>
        <p class="field-help">Table times follow regular and special opening hours. Each reservation lasts 90 minutes.</p>
        <form method="post" action="/admin/bookings/settings">{token}
          <label class="admin-check"><input type="checkbox" name="enabled" value="1"{checked}> Accept online table bookings</label>
          <div class="booking-fields">
            <label>Dining seats<input type="number" name="seats" min="1" max="{booking_floor.CAPACITY}" value="{min(config["seats"], booking_floor.CAPACITY)}" required></label>
            <label>Maximum party size<input type="number" name="max_party" min="1" max="20" value="{config["max_party"]}" required></label>
          </div>
          <button>Save booking settings</button>
        </form>
      </section>
    </section>"""
