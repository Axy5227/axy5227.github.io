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


def view(rows, instant, visible_references, service_open, *, move_links=None, targets=None, drag_bookings=None):
    clock = instant.isoformat()
    active = [row for row in rows if row["starts_at"] <= clock < row["ends_at"]]
    occupied = {int(table): row for row in active if row["table_numbers"] for table in row["table_numbers"].split(",")}
    tiles = []
    for table, seats in SEATS.items():
        reservation = occupied.get(table)
        state = reservation["status"] if reservation else "free" if service_open else "closed"
        label = {"confirmed": "Booked", "seated": "Seated", "free": "Free", "closed": "Closed"}[state]
        slot = ""
        if reservation:
            start, end = (datetime.fromisoformat(reservation[field]).strftime("%H:%M") for field in ("starts_at", "ends_at"))
            slot = f'<small>{start}–{end}</small>'
        tile = (f'<strong><span>Table</span> {table:02d}</strong>'
                f'<small>{seats} <span>seats</span></small><span class="floor-state">{label}</span>{slot}')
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
        tiles.append(f'<li data-floor-table="{table}">{tile}{grip}</li>')
    unassigned = sum(not row["table_numbers"] for row in active)
    reminder = (f'<p class="field-help"><strong>{unassigned}</strong> '
                '<span>Active reservations without an assigned table</span></p>') if unassigned else ""
    return (f'<div class="dining-room"><div class="floor-edges"><span>Windows</span><span>Kitchen</span></div>'
            f'<ol class="floor-tables" aria-label="Restaurant tables">{"".join(tiles)}</ol>'
            f'<p class="floor-door">Entrance</p></div>{reminder}')
