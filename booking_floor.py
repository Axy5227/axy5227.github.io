"""The restaurant's tables, shared allocation rules and staff floor plan."""

from datetime import datetime
from html import escape
from itertools import combinations
import json


SEATS = {1: 2, 2: 4, 3: 4, 4: 2, 5: 4, 6: 8}
CAPACITY = sum(SEATS.values())
NEIGHBORS = {1: {2, 4}, 2: {1, 3, 5}, 3: {2, 6}, 4: {1, 5}, 5: {2, 4, 6}, 6: {3, 5}}


def connected(tables):
    reached = {tables[0]}
    while True:
        nearby = reached | (set(tables) & set.union(*(NEIGHBORS[table] for table in reached)))
        if nearby == reached:
            return len(reached) == len(tables)
        reached = nearby


TABLE_GROUPS = sorted(
    (sum(SEATS[table] for table in group), len(group), group)
    for size in range(1, len(SEATS) + 1) for group in combinations(SEATS, size) if connected(group)
)


def active_between(db, start, end):
    return db.execute("""SELECT * FROM bookings WHERE starts_at < ? AND ends_at > ?
                         AND status IN ('confirmed', 'seated') ORDER BY starts_at, id""",
                      (end.isoformat(), start.isoformat())).fetchall()


def allocate(rows, start, end, guests, seat_limit):
    overlapping = [row for row in rows if row["starts_at"] < end and row["ends_at"] > start]
    if any(not row["table_numbers"] for row in overlapping):
        return ()
    # Occupancy rises only when another party arrives. Check each point in the visit.
    for time in {start, *(row["starts_at"] for row in overlapping if row["starts_at"] > start)}:
        occupied = sum(row["guests"] for row in overlapping if row["starts_at"] <= time < row["ends_at"])
        if occupied + guests > seat_limit:
            return ()
    taken = {int(table) for row in overlapping for table in row["table_numbers"].split(",")}
    return next((group for seats, _, group in TABLE_GROUPS
                 if seats >= guests and taken.isdisjoint(group)), ())


def backfill(db):
    allocated = []
    for row in db.execute("SELECT * FROM bookings WHERE status IN ('confirmed', 'seated') ORDER BY starts_at, id"):
        tables = allocate(allocated, row["starts_at"], row["ends_at"], row["guests"], CAPACITY)
        if tables:
            assigned = dict(row, table_numbers=','.join(map(str, tables)))
            db.execute("UPDATE bookings SET table_numbers = ? WHERE id = ?", (assigned["table_numbers"], row["id"]))
            allocated.append(assigned)


def move_targets(db, booking):
    start, end = (datetime.fromisoformat(booking[field]) for field in ("starts_at", "ends_at"))
    others = [row for row in active_between(db, start, end) if row["id"] != booking["id"]]
    taken = {int(value) for row in others for value in row["table_numbers"].split(",") if value}
    unknown = any(not row["table_numbers"] for row in others)
    current = {int(value) for value in booking["table_numbers"].split(",") if value}
    guests = booking["guests"]
    targets = {}
    for table, seats in SEATS.items():
        if table in current:
            targets[table] = ((), "Current table")
        elif unknown or table in taken:
            targets[table] = ((), "Unavailable for this period")
        elif guests <= seats:
            targets[table] = ((table,), "")
        elif guests <= max(SEATS.values()):
            targets[table] = ((), "Too small")
        else:
            group = next((group for capacity, _, group in TABLE_GROUPS
                          if capacity >= guests and table in group and taken.isdisjoint(group)), ())
            targets[table] = (group, "" if group else "No available table group")
    return targets


CHAIRS = {
    2: ((42, 3, 16, 10), (42, 47, 16, 10)),
    4: ((42, 1, 16, 10), (42, 49, 16, 10), (19, 22, 10, 16), (71, 22, 10, 16)),
    8: ((20, 4, 16, 10), (42, 4, 16, 10), (64, 4, 16, 10), (20, 46, 16, 10), (42, 46, 16, 10),
        (64, 46, 16, 10), (2, 22, 10, 16), (88, 22, 10, 16)),
}
TOPS = {2: (37, 16, 26, 28), 4: (31, 13, 38, 34), 8: (14, 17, 72, 26)}


def furniture(seats):
    """Draw a table from above with one chair per seat."""
    chairs = "".join(f'<rect class="floor-chair" x="{x}" y="{y}" width="{w}" height="{h}" rx="3"/>'
                     for x, y, w, h in CHAIRS[seats])
    x, y, w, h = TOPS[seats]
    return (f'<svg class="floor-furniture" viewBox="0 0 100 60" aria-hidden="true" focusable="false">{chairs}'
            f'<rect class="floor-top" x="{x}" y="{y}" width="{w}" height="{h}" rx="4"/></svg>')


def view(rows, instant, visible_references, service_open, *, move_links=None, targets=None, drag_bookings=None,
         upcoming=()):
    clock = instant.isoformat()
    active = [row for row in rows if row["starts_at"] <= clock < row["ends_at"]]
    occupied = {int(table): row for row in active if row["table_numbers"] for table in row["table_numbers"].split(",")}
    following = {}
    for row in upcoming:
        for table in filter(None, row["table_numbers"].split(",")):
            following.setdefault(int(table), row["starts_at"][11:16])
    tiles = []
    for table, seats in SEATS.items():
        reservation = occupied.get(table)
        state = reservation["status"] if reservation else "free" if service_open else "closed"
        label = {"confirmed": "Booked", "seated": "Seated", "free": "Free", "closed": "Closed"}[state]
        details = ""
        if reservation:
            start, end = (datetime.fromisoformat(reservation[field]).strftime("%H:%M") for field in ("starts_at", "ends_at"))
            details = (f'<small class="floor-time">{start}–{end}</small>'
                       f'<small class="floor-guest"><span data-user-content>{escape(reservation["name"])}</span>'
                       f' · {reservation["guests"]} <span>guests</span></small>')
        elif table in following and state == "free":
            details = f'<small class="floor-next"><span>Next booking</span> {following[table]}</small>'
        tile = (f'{furniture(seats)}<strong><span>Table</span> {table:02d}</strong>'
                f'<small>{seats} <span>seats</span></small><span class="floor-state">{label}</span>{details}')
        attributes = f'class="floor-table" data-state="{state}" data-table="{table}"'
        if targets is not None:
            group, reason = targets[table]
            if group:
                value = ",".join(map(str, group))
                label = "Move here" if len(group) == 1 else "Move to tables"
                table_list = f' <span>{", ".join(f"{number:02d}" for number in group)}</span>' if len(group) > 1 else ""
                tile += f'<span class="floor-action"><span>{label}</span>{table_list}</span>'
                tile = f'<button {attributes} data-target="true" name="tables" value="{value}">{tile}</button>'
            else:
                tile += f'<small class="floor-reason">{reason}</small>'
                tile = f'<div {attributes}>{tile}</div>'
        elif move_links is not None:
            destination = move_links.get(reservation["reference"]) if reservation else None
            if destination:
                tile += '<small class="floor-action">Select booking</small>'
                tile = f'<a {attributes} href="{escape(destination, quote=True)}">{tile}</a>'
            else:
                tile = f'<div {attributes}>{tile}</div>'
        elif reservation and reservation["reference"] in visible_references:
            tile = f'<a {attributes} href="#booking-{reservation["reference"]}">{tile}</a>'
        else:
            tile = f'<div {attributes}>{tile}</div>'
        grip = ""
        if reservation and drag_bookings and reservation["reference"] in drag_bookings:
            url, valid_targets = drag_bookings[reservation["reference"]]
            destinations = {key: (",".join(map(str, group)), reason) for key, (group, reason) in valid_targets.items()}
            payload = escape(json.dumps(destinations, separators=(",", ":")), quote=True)
            grip = (f'<a class="floor-grip" href="{url}" draggable="false" data-booking-ref="{reservation["reference"]}" '
                    f'data-assigned="{reservation["table_numbers"]}" data-move-targets="{payload}">'
                    '<span class="visually-hidden">Move booking</span><span aria-hidden="true">⠿</span></a>')
        tiles.append(f'<li data-floor-table="{table}" data-seats="{seats}">{tile}{grip}</li>')
    unassigned = sum(not row["table_numbers"] for row in active)
    reminder = (f'<p class="field-help"><strong>{unassigned}</strong> '
                '<span>Active reservations without an assigned table</span></p>') if unassigned else ""
    legend = "".join(f'<li data-state="{state}">{label}</li>' for state, label in
                     (("free", "Free"), ("confirmed", "Booked"), ("seated", "Seated"), ("closed", "Closed")))
    return (f'<div class="dining-room"><p class="floor-windows"><span>Windows</span></p>'
            f'<ol class="floor-tables" aria-label="Restaurant tables">{"".join(tiles)}</ol>'
            '<div class="floor-service"><p class="floor-door"><span>Entrance</span></p>'
            '<p class="floor-kitchen"><span>Kitchen</span> · <span>Pizza oven</span></p></div></div>'
            f'<ul class="floor-legend" aria-label="Table status">{legend}</ul>{reminder}')
