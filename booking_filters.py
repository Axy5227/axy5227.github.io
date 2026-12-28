"""Filters for the staff booking page. One filter bar narrows the floor plan and the reservation list."""

from datetime import date, datetime, timedelta
from html import escape
import re
from urllib.parse import urlencode

PERIODS = {"day": "Chosen date", "today": "Today", "tomorrow": "Tomorrow", "week": "This week"}
STATUSES = {
    "active": "Active bookings", "all": "All bookings", "confirmed": "Upcoming", "seated": "Arrived",
    "completed": "Completed", "cancelled": "Cancelled", "no_show": "No show",
}
OCCUPANCY = {"all": "All tables", "free": "Free tables only", "taken": "Occupied tables only"}
QUICK = {"soon": "Arriving soon", "late": "Not arrived yet", "unassigned": "No table"}
QUICK_HELP = {"soon": "Due in the next 30 minutes", "late": "Start time passed, not seated",
              "unassigned": "Active bookings without a table"}
# Default values. A filter that differs from its default counts as active.
DEFAULTS = {"period": "day", "from": "", "until": "", "filter": "active", "table": "",
            "occupancy": "all", "q": "", "special": "", "quick": ""}
# The date and floor plan time say what is shown, not what is filtered out, so they
# are carried in links but not counted.
KEYS = ("date", "time", *DEFAULTS)
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
SOON = timedelta(minutes=30)


def parse(query, today, tables):
    """Return clean filter values from the query, falling back to the defaults."""
    values = {key: str(query.get(key, default)).strip() for key, default in DEFAULTS.items()}
    choices = {"period": PERIODS, "filter": STATUSES, "occupancy": OCCUPANCY, "quick": QUICK}
    for key, allowed in choices.items():
        if values[key] and values[key] not in allowed:
            values[key] = DEFAULTS[key]
    for key in ("from", "until"):
        if not CLOCK.fullmatch(values[key]):
            values[key] = ""
    if values["from"] and values["until"] and values["until"] < values["from"]:
        values["from"], values["until"] = values["until"], values["from"]
    if not values["table"].isdecimal() or int(values["table"]) not in tables:
        values["table"] = ""
    values["q"] = values["q"][:80]
    values["special"] = "1" if values["special"] == "1" else ""
    try:
        chosen = date.fromisoformat(str(query.get("date", "")))
    except ValueError:
        chosen = today
    if values["period"] == "today":
        chosen = today
    elif values["period"] == "tomorrow":
        chosen = today + timedelta(days=1)
    return values, chosen


def active_count(values):
    return sum(values[key] != default for key, default in DEFAULTS.items() if key != "period") + (
        values["period"] == "week")


def days(values, chosen):
    """The dates the reservation list covers: one day, or Monday to Sunday of its week."""
    if values["period"] == "week":
        monday = chosen - timedelta(days=chosen.weekday())
        return monday, monday + timedelta(days=7)
    return chosen, chosen + timedelta(days=1)


def searchable(value):
    return " ".join(value.casefold().split())


def matches(row, values, instant):
    """True when a booking passes every filter except the date and the table occupancy."""
    status = row["status"]
    if values["filter"] == "active" and status not in ("confirmed", "seated"):
        return False
    if values["filter"] not in ("active", "all") and status != values["filter"]:
        return False
    start = datetime.fromisoformat(row["starts_at"])
    clock = start.strftime("%H:%M")
    if values["from"] and clock < values["from"]:
        return False
    if values["until"] and clock > values["until"]:
        return False
    tables = [number for number in row["table_numbers"].split(",") if number]
    if values["table"] and values["table"] not in tables:
        return False
    if values["q"]:
        words = searchable(values["q"]).split()
        digits = "".join(c for c in values["q"] if c.isdigit())
        text = searchable(f'{row["name"]} {row["reference"]} {row["phone"]}')
        phone = "".join(c for c in row["phone"] if c.isdigit())
        if not all(word in text for word in words) and not (len(digits) >= 3 and digits in phone):
            return False
    if values["special"] and not (row["note"] or "").strip():
        return False
    quick = values["quick"]
    if quick == "soon" and not (status == "confirmed" and instant <= start <= instant + SOON):
        return False
    if quick == "late" and not (status == "confirmed" and start <= instant):
        return False
    if quick == "unassigned" and (tables or status not in ("confirmed", "seated")):
        return False
    return True


def dimmed_tables(tables, occupied, values, instant):
    """Floor plan tables that the filters leave out. occupied maps a table to its booking."""
    dimmed = set()
    for table in tables:
        booking = occupied.get(table)
        if values["table"] and str(table) != values["table"]:
            dimmed.add(table)
        elif values["occupancy"] == "free" and booking:
            dimmed.add(table)
        elif values["occupancy"] == "taken" and not booking:
            dimmed.add(table)
        elif booking and not matches(booking, values, instant):
            dimmed.add(table)
        elif not booking and (values["q"] or values["special"] or values["quick"]):
            # A search or a booking filter is about bookings, so empty tables step back.
            dimmed.add(table)
    return dimmed


def link_query(values, chosen, clock, **changes):
    """Query for a link that keeps every filter, leaving defaults out of the address."""
    query = {"date": chosen.isoformat(), "time": clock}
    query.update({key: value for key, value in values.items() if value != DEFAULTS[key]})
    query.update(changes)
    return {key: value for key, value in query.items() if value not in ("", None)}


def hidden_fields(values, chosen, clock):
    return "".join(f'<input type="hidden" name="{key}" value="{escape(str(value), quote=True)}">'
                   for key, value in link_query(values, chosen, clock).items())


def options(choices, selected):
    return "".join(f'<option value="{value}"{" selected" if value == selected else ""}>{label}</option>'
                   for value, label in choices.items())


def bar(values, chosen, clock, tables):
    """The filter form, quick buttons and the reset link with the number of active filters."""
    table_options = '<option value="">All tables</option>' + "".join(
        f'<option value="{table}"{" selected" if str(table) == values["table"] else ""}>{table:02d}</option>'
        for table in tables)
    checked = " checked" if values["special"] else ""
    count = active_count(values)
    reset_query = urlencode({"date": chosen.isoformat(), "time": clock, "reset": "1"})
    reset = (f'<a class="button secondary booking-reset" href="/admin/bookings?{escape(reset_query, quote=True)}">'
             f'<span>Reset filters</span> <span class="filter-count">{count}<span class="visually-hidden"> <span>active</span></span></span></a>'
             if count else '<p class="field-help booking-reset">No filters active</p>')
    quick = []
    for key, label in QUICK.items():
        pressed = values["quick"] == key
        target = link_query(values, chosen, clock, quick="" if pressed else key)
        current = ' aria-current="true"' if pressed else ""
        quick.append(f'<a class="button secondary quick-filter"{current} '
                     f'href="/admin/bookings?{escape(urlencode(target), quote=True)}#booking-floor" '
                     f'title="{QUICK_HELP[key]}"><span>{label}</span></a>')
    quick_field = f'<input type="hidden" name="quick" value="{values["quick"]}">' if values["quick"] else ""
    return f"""<form class="booking-admin-filter" method="get" action="/admin/bookings" id="booking-filters">
        <div class="booking-filter-grid">
          <label><span id="period-label">Period</span><select name="period" aria-labelledby="period-label">{options(PERIODS, values["period"])}</select></label>
          <label><span>Date</span><input type="date" name="date" value="{chosen}"></label>
          <label><span>Floor plan time</span><input type="time" name="time" value="{clock}"></label>
          <label><span>Arriving from</span><input type="time" name="from" value="{values["from"]}"></label>
          <label><span>Arriving until</span><input type="time" name="until" value="{values["until"]}"></label>
          <label><span id="booking-status-label">Booking status</span><select name="filter" aria-labelledby="booking-status-label">{options(STATUSES, values["filter"])}</select></label>
          <label><span id="table-filter-label">Table</span><select name="table" aria-labelledby="table-filter-label">{table_options}</select></label>
          <label><span id="occupancy-label">Floor plan tables</span><select name="occupancy" aria-labelledby="occupancy-label">{options(OCCUPANCY, values["occupancy"])}</select></label>
          <label class="booking-search"><span>Search bookings</span><input type="search" name="q" value="{escape(values["q"], quote=True)}" maxlength="80" placeholder="Name, phone or booking number"></label>
          <label class="admin-check booking-special"><input type="checkbox" name="special" value="1"{checked}> <span>Only allergies or notes</span></label>
        </div>{quick_field}
        <div class="booking-filter-actions"><button type="submit" class="secondary">Apply filters</button>{reset}</div>
      </form>
      <nav class="quick-filters" aria-label="Quick filters">{"".join(quick)}</nav>
      <script src="/booking-filters.js" defer></script>"""
