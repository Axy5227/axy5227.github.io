"""Opening hours and pickup estimates for one restaurant."""

from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo

LOCAL_ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DEFAULT_HOURS = [None, *([["11:00", "22:00"]] * 6)]
PICKUP_INTERVAL = 15
PICKUP_DAYS = 7
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def settings(db):
    row = db.execute("SELECT hours, lead, paused, capacity FROM shop_settings WHERE id = 1").fetchone()
    specials = {entry["date"]: [entry["opens"], entry["closes"]] if entry["opens"] else None
                for entry in db.execute("SELECT * FROM special_hours ORDER BY date")}
    return {"hours": json.loads(row["hours"]), "lead": row["lead"], "paused": bool(row["paused"]),
            "capacity": row["capacity"], "specials": specials}


def hours_for(config, day):
    return config.get("specials", {}).get(day.date().isoformat(), config["hours"][day.weekday()])


def update_special_hours(db, form):
    try:
        day = date.fromisoformat(form.get("date", ""))
    except ValueError:
        raise ValueError("Choose a valid calendar date.") from None
    if form.get("remove") == "1":
        db.execute("DELETE FROM special_hours WHERE date = ?", (day.isoformat(),))
        return
    start, end = form.get("from", ""), form.get("to", "")
    if form.get("closed") == "1":
        start, end = None, None
    elif not CLOCK.fullmatch(start) or not CLOCK.fullmatch(end) or start >= end:
        raise ValueError("Set a valid opening time and a later closing time for the special date.")
    db.execute("""INSERT INTO special_hours VALUES (?, ?, ?)
                  ON CONFLICT (date) DO UPDATE SET opens = excluded.opens, closes = excluded.closes""",
               (day.isoformat(), start, end))


def pickup_bucket(value):
    minute = int(value[14:16])
    return f"{value[:14]}{minute // PICKUP_INTERVAL * PICKUP_INTERVAL:02d}"


def demo_payment_cutoff():
    return (datetime.now(timezone.utc) - timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")


def pickup_load(db, start, end):
    rows = db.execute("""SELECT pickup_at FROM orders WHERE pickup_at >= ? AND pickup_at < ?
                        AND status <> 'cancelled'
                        AND (payment NOT IN ('demo', 'qr') OR paid = 1
                             OR created >= ?)""", (start, end, demo_payment_cutoff()))
    return Counter(pickup_bucket(row["pickup_at"]) for row in rows)


def available_pickups(db, config, window, slots):
    """Filter scheduled and ASAP pickup times using the same 15-minute capacity."""
    candidates = list(slots)
    first = window.get("pickup_at")
    if window["available"] and first:
        candidates.append(first)
    if not candidates:
        return window, []
    start, end = min(candidates)[:10], max(candidates)[:10]
    load = pickup_load(db, start, (date.fromisoformat(end) + timedelta(days=1)).isoformat())
    capacity = config["capacity"]
    remaining = [slot for slot in slots if load[pickup_bucket(slot)] < capacity]
    if window["available"] and first and load[pickup_bucket(first)] >= capacity:
        day = first[:10]
        next_slot = next((slot for slot in remaining if slot.startswith(day) and slot >= first), None)
        if next_slot:
            window = dict(window, pickup_at=next_slot,
                          message=f"Estimated pickup {display_at(datetime.fromisoformat(next_slot))}.")
        else:
            window = dict(window, available=False, pickup_at=None, reason="pickup_full",
                          message="Today's pickup slots are full. Choose a later date.")
    return window, remaining


def update_hours(db, form):
    lead = form.get("lead", "")
    if not lead.isascii() or not lead.isdigit() or not 5 <= int(lead) <= 180:
        raise ValueError("Enter a pickup preparation time between 5 and 180 minutes.")
    capacity = form.get("capacity", "")
    if not capacity.isascii() or not capacity.isdecimal() or not 1 <= int(capacity) <= 60:
        raise ValueError("Enter a pickup capacity between 1 and 60 orders per 15 minutes.")
    hours = []
    for index, day in enumerate(DAYS):
        if form.get(f"day{index}") != "1":
            hours.append(None)
            continue
        start = form.get(f"from{index}", "")
        end = form.get(f"to{index}", "")
        if not CLOCK.fullmatch(start) or not CLOCK.fullmatch(end) or start >= end:
            raise ValueError(f"Set a valid opening time and a later closing time for {day}.")
        hours.append([start, end])
    db.execute("UPDATE shop_settings SET hours = ?, lead = ?, capacity = ? WHERE id = 1", (json.dumps(hours), int(lead), int(capacity)))


def display_at(value):
    return f"{value.strftime('%H:%M')} Vietnam time"


def next_opening(config, local):
    lead = timedelta(minutes=config["lead"])
    for offset in range(8):
        day = local + timedelta(days=offset)
        hours = hours_for(config, day)
        if not hours:
            continue
        start_hour, start_minute = map(int, hours[0].split(":"))
        end_hour, end_minute = map(int, hours[1].split(":"))
        opening = day.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)
        closing = day.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
        if opening > local and opening + lead <= closing:
            return opening.isoformat(timespec="seconds")
    return None


def pickup_slots(config, now=None):
    if config["paused"]:
        return []
    local = (now or datetime.now(timezone.utc)).astimezone(LOCAL_ZONE)
    lead = timedelta(minutes=config["lead"])
    slots = []
    for offset in range(PICKUP_DAYS):
        day = local + timedelta(days=offset)
        hours = hours_for(config, day)
        if not hours:
            continue
        start, end = (int(value[:2]) * 60 + int(value[3:]) for value in hours)
        midnight = day.replace(hour=0, minute=0, second=0, microsecond=0)
        earliest = max(local, midnight + timedelta(minutes=start)) + lead
        first = ((start + PICKUP_INTERVAL - 1) // PICKUP_INTERVAL) * PICKUP_INTERVAL
        for minute in range(first, end + 1, PICKUP_INTERVAL):
            slot = midnight + timedelta(minutes=minute)
            if slot >= earliest:
                slots.append(slot.isoformat(timespec="seconds"))
    return slots


def order_window(config, now=None):
    instant = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local = instant.astimezone(LOCAL_ZONE)
    pickup = (instant + timedelta(minutes=config["lead"])).astimezone(LOCAL_ZONE)
    today = hours_for(config, local)
    clock = local.strftime("%H:%M")
    if config["paused"]:
        message = "Online orders are paused. Check back later."
    elif not today or not today[0] <= clock < today[1]:
        message = "Online ordering is closed. Check the opening hours below."
    elif pickup.date() != local.date() or (pickup.hour, pickup.minute, pickup.second) > (
            int(today[1][:2]), int(today[1][3:]), 0):
        message = "Ordering has closed for today. There is not enough time to prepare another order."
    else:
        return {"available": True, "message": f"Estimated pickup {display_at(pickup)}.",
                "pickup_at": pickup.isoformat(timespec="seconds"), "hours": config["hours"]}
    return {"available": False, "message": message, "pickup_at": None, "hours": config["hours"],
            "next_opening_at": None if config["paused"] else next_opening(config, local)}
