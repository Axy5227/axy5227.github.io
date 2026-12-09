"""Opening hours and pickup estimates for one restaurant."""

from datetime import datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo

LOCAL_ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DEFAULT_HOURS = [None, *([["11:00", "22:00"]] * 6)]
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def settings(db):
    row = db.execute("SELECT hours, lead, paused FROM shop_settings WHERE id = 1").fetchone()
    return {"hours": json.loads(row["hours"]), "lead": row["lead"], "paused": bool(row["paused"])}


def update_hours(db, form):
    lead = form.get("lead", "")
    if not lead.isascii() or not lead.isdigit() or not 5 <= int(lead) <= 180:
        raise ValueError("Enter a pickup preparation time between 5 and 180 minutes.")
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
    db.execute("UPDATE shop_settings SET hours = ?, lead = ? WHERE id = 1", (json.dumps(hours), int(lead)))


def display_at(value):
    return f"{value.strftime('%H:%M')} Vietnam time"


def order_window(config, now=None):
    instant = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local = instant.astimezone(LOCAL_ZONE)
    pickup = (instant + timedelta(minutes=config["lead"])).astimezone(LOCAL_ZONE)
    today = config["hours"][local.weekday()]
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
    return {"available": False, "message": message, "pickup_at": None, "hours": config["hours"]}
