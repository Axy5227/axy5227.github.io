"""The restaurant's tables, shared allocation rules and staff floor plan."""

from datetime import datetime
from html import escape
from itertools import combinations
import json


# The dining room is 100 units wide and 72 deep. Each table has seats, a shape
# and its place in the room: left, top, width and height in those units.
ROOM = (100, 72)
TABLES = {
    1: (4, "booth", 2, 2, 18, 12), 2: (4, "booth", 22, 2, 18, 12),
    3: (4, "booth", 60, 2, 18, 12), 4: (4, "booth", 80, 2, 18, 12),
    5: (6, "long", 2, 19, 16, 10), 6: (6, "long", 2, 31, 16, 10), 7: (8, "long", 2, 43, 16, 11),
    8: (4, "square", 24, 19, 9, 9), 9: (4, "square", 35, 19, 9, 9),
    10: (4, "square", 24, 31, 9, 9), 11: (4, "square", 35, 31, 9, 9),
    12: (2, "round", 24, 43, 9, 9), 13: (2, "round", 35, 43, 9, 9),
    14: (4, "square", 51, 19, 9, 9), 15: (4, "square", 62, 19, 9, 9),
    16: (4, "square", 51, 31, 9, 9), 17: (4, "square", 62, 31, 9, 9),
    18: (2, "round", 51, 43, 9, 9), 19: (2, "round", 62, 43, 9, 9),
    20: (2, "round", 78, 19, 9, 9), 21: (2, "round", 89, 19, 9, 9),
    22: (2, "round", 78, 31, 9, 9), 23: (2, "round", 89, 31, 9, 9),
    24: (2, "round", 78, 43, 9, 9), 25: (2, "round", 89, 43, 9, 9),
}
SEATS = {table: spec[0] for table, spec in TABLES.items()}
CAPACITY = sum(SEATS.values())
OLD_CAPACITY = 24


def grid(first):
    """Neighbours in a block of two columns and three rows, numbered row by row."""
    a, b, c, d, e, f = range(first, first + 6)
    return {a: {b, c}, b: {a, d}, c: {a, d, e}, d: {b, c, f}, e: {c, f}, f: {d, e}}


# Staff push together only tables that stand next to each other.
NEIGHBORS = {1: set(), 2: set(), 3: set(), 4: set(), 5: {6}, 6: {5, 7}, 7: {6},
             **grid(8), **grid(14), **grid(20)}
MAX_GROUP = 3


def connected(tables):
    reached = {tables[0]}
    while True:
        nearby = reached | (set(tables) & set.union(*(NEIGHBORS[table] for table in reached)))
        if nearby == reached:
            return len(reached) == len(tables)
        reached = nearby


TABLE_GROUPS = sorted(
    (sum(SEATS[table] for table in group), len(group), group)
    for size in range(1, MAX_GROUP + 1) for group in combinations(SEATS, size) if connected(group)
)


def active_between(db, start, end):
    return db.execute("""SELECT * FROM booking_details WHERE starts_at < ? AND ends_at > ?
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


def move_targets(db, booking):
    start, end = (datetime.fromisoformat(booking[field]) for field in ("starts_at", "ends_at"))
    others = [row for row in active_between(db, start, end) if row["id"] != booking["id"]]
    taken = {int(value) for row in others for value in row["table_numbers"].split(",") if value}
    # The plan shows the room at one moment; a table can look free and still be
    # booked later in this visit. Say from when, so staff see why it is blocked.
    booked_from = {}
    for row in others:
        for value in filter(None, row["table_numbers"].split(",")):
            booked_from[int(value)] = min(booked_from.get(int(value), row["starts_at"]), row["starts_at"])
    unknown = any(not row["table_numbers"] for row in others)
    current = {int(value) for value in booking["table_numbers"].split(",") if value}
    guests = booking["guests"]
    targets = {}
    for table, seats in SEATS.items():
        if table in current:
            targets[table] = ((), "Current table")
        elif table in taken:
            start_time = max(booked_from[table], booking["starts_at"])
            targets[table] = ((), "Unavailable for this period" if start_time == booking["starts_at"]
                              else f"Booked from {start_time[11:16]}")
        elif unknown:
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


def furniture(shape, seats, width, height):
    """Draw a table and its chairs from above, in the table's own units."""
    w, h = width * 10, height * 10
    chairs, parts = [], []
    if shape == "booth":
        parts.append(f'<path class="floor-sofa" d="M{w*.06},{h*.12} h{w*.16} v{h*.76} h-{w*.16} z '
                     f'M{w*.78},{h*.12} h{w*.16} v{h*.76} h-{w*.16} z"/>')
        top = f'<ellipse class="floor-top" cx="{w/2}" cy="{h/2}" rx="{w*.24}" ry="{h*.3}"/>'
    elif shape == "long":
        per_side = seats // 2
        step = w * .76 / per_side
        for index in range(per_side):
            x = w * .12 + step * index + step * .15
            chairs += [(x, h * .02, step * .7, h * .2), (x, h * .78, step * .7, h * .2)]
        top = f'<rect class="floor-top" x="{w*.1}" y="{h*.25}" width="{w*.8}" height="{h*.5}" rx="8"/>'
    elif shape == "square":
        chairs += [(w * .35, h * .03, w * .3, h * .15), (w * .35, h * .82, w * .3, h * .15),
                   (w * .03, h * .35, w * .15, h * .3), (w * .82, h * .35, w * .15, h * .3)]
        top = f'<rect class="floor-top" x="{w*.2}" y="{h*.2}" width="{w*.6}" height="{h*.6}" rx="8"/>'
    else:
        chairs += [(w * .04, h * .35, w * .17, h * .3), (w * .79, h * .35, w * .17, h * .3)]
        top = f'<circle class="floor-top" cx="{w/2}" cy="{h/2}" r="{min(w, h)*.3}"/>'
    parts += [f'<rect class="floor-chair" x="{x:.0f}" y="{y:.0f}" width="{cw:.0f}" height="{ch:.0f}" rx="6"/>'
              for x, y, cw, ch in chairs]
    return (f'<svg class="floor-furniture" viewBox="0 0 {w} {h}" aria-hidden="true" focusable="false">'
            f'{"".join(parts)}{top}</svg>')


def placement_css():
    """CSS for each table's place in the room. style.css holds a copy, checked by the tests."""
    room_width, room_height = ROOM
    return "\n".join(
        f'.floor-tables > [data-floor-table="{table}"] {{ left: {left / room_width:.2%}; top: {top / room_height:.2%}; '
        f'width: {width / room_width:.2%}; height: {height / room_height:.2%}; }}'
        for table, (_, _, left, top, width, height) in TABLES.items())


def guest_name(name):
    """Return the name a waiter uses on a small table tile: first name and last initial."""
    words = name.split()
    if not words:
        return ""
    return words[0] if len(words) == 1 else f"{words[0]} {words[-1][0]}."


def view(rows, instant, visible_references, service_open, *, move_links=None, targets=None, drag_bookings=None, dimmed=(),
         upcoming=()):
    clock = instant.isoformat()
    active = [row for row in rows if row["starts_at"] <= clock < row["ends_at"]]
    occupied = {int(table): row for row in active if row["table_numbers"] for table in row["table_numbers"].split(",")}
    following = {}
    for row in upcoming:
        for table in filter(None, row["table_numbers"].split(",")):
            following.setdefault(int(table), row["starts_at"][11:16])
    tiles = []
    for table, (seats, shape, *_ ) in TABLES.items():
        reservation = occupied.get(table)
        state = reservation["status"] if reservation else "free" if service_open else "closed"
        label = {"confirmed": "Booked", "seated": "Seated", "free": "Free", "closed": "Closed"}[state]
        if reservation:
            start, end = (datetime.fromisoformat(reservation[field]).strftime("%H:%M") for field in ("starts_at", "ends_at"))
            line = start
            details = (f'<span class="visually-hidden">–{end} <span data-user-content>{escape(reservation["name"])}</span>'
                       f' · {reservation["guests"]} <span>guests</span></span>')
            hint = f'{escape(reservation["name"], quote=True)} · {reservation["guests"]} · {start}–{end}'
            # Waiters greet arriving guests by name, so the tile shows it. The full
            # name is read out with the details; the short visible one is skipped.
            name = (f'<small class="floor-name" aria-hidden="true" data-user-content>'
                    f'{escape(guest_name(reservation["name"]))}</small>')
            if reservation["note"]:
                # A mark on the tile tells the waiter to read the allergies or requests.
                name += '<span class="floor-note" aria-hidden="true">!</span>'
                details += '<span class="visually-hidden"><span>Has allergies or requests</span></span>'
                hint += f' · {escape(reservation["note"], quote=True)}'
        else:
            line = f'{seats}<span class="visually-hidden"> <span>seats</span></span>'
            details = (f'<span class="visually-hidden"><span>Next booking</span> {following[table]}</span>'
                       if table in following and state == "free" else "")
            hint = f"{seats} · {following.get(table, '')}".rstrip(" ·")
            name = ""
        tile = (f'{furniture(shape, seats, *TABLES[table][4:])}<span class="floor-label">'
                f'<strong><span class="visually-hidden">Table</span> {table:02d}</strong>'
                f'<small class="floor-line">{line}</small>{name}'
                f'<span class="visually-hidden floor-state">{label}</span>{details}</span>')
        attributes = f'class="floor-table" data-state="{state}" data-table="{table}" title="{hint}"'
        if table in dimmed:
            attributes += ' data-filtered="out"'
        if targets is not None:
            group, reason = targets[table]
            if group:
                value = ",".join(map(str, group))
                label = "Move here" if len(group) == 1 else "Move to tables"
                table_list = f' {", ".join(f"{number:02d}" for number in group)}' if len(group) > 1 else ""
                tile += f'<span class="visually-hidden"><span>{label}</span>{table_list}</span>'
                tile = f'<button {attributes} data-target="true" name="tables" value="{value}">{tile}</button>'
            else:
                tile += f'<span class="visually-hidden">{reason}</span>'
                tile = f'<div {attributes} data-unavailable="true">{tile}</div>'
        elif move_links is not None:
            destination = move_links.get(reservation["reference"]) if reservation else None
            if destination:
                tile += '<span class="visually-hidden">Select booking</span>'
                tile = f'<a {attributes} data-selectable="true" href="{escape(destination, quote=True)}">{tile}</a>'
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
        tiles.append(f'<li data-floor-table="{table}" data-seats="{seats}" data-shape="{shape}">{tile}{grip}</li>')
    unassigned = sum(not row["table_numbers"] for row in active)
    reminder = (f'<p class="field-help"><strong>{unassigned}</strong> '
                '<span>Active reservations without an assigned table</span></p>') if unassigned else ""
    legend = "".join(f'<li data-state="{state}">{label}</li>' for state, label in
                     (("free", "Free"), ("confirmed", "Booked"), ("seated", "Seated"), ("closed", "Closed")))
    zones = "".join(f'<span class="floor-zone floor-{name}"><span>{label}</span></span>' for name, label in (
        ("entrance", "Entrance"), ("windows", "Windows"), ("toilets", "Toilets"), ("bar", "Bar"),
        ("kitchen", "Kitchen"), ("oven", "Pizza oven")))
    return (f'<div class="floor-scroll" role="group" aria-label="Dining room floor plan" tabindex="0"><div class="dining-room">{zones}'
            f'<ol class="floor-tables" aria-label="Restaurant tables">{"".join(tiles)}</ol></div></div>'
            '<p class="field-help floor-swipe">Swipe sideways to see the whole room.</p>'
            f'<ul class="floor-legend" aria-label="Table status">{legend}</ul>{reminder}')
