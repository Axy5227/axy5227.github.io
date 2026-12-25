"""A free dessert around the customer's birthday. Only the day and month are saved."""

from datetime import date, datetime, time as clock, timedelta
import time

import catalog
import operations


DAY = 24 * 3600
AROUND = timedelta(days=7)
CHANGE_SECONDS = 365 * DAY
# Next year's gift opens at the earliest 351 days after this year's was given.
GIFT_SECONDS = 340 * DAY
DESSERT = "tiramisu"


def on(month, day, year):
    try:
        return date(year, month, day)
    except ValueError:
        return date(year, 2, 28)


def closing(month, day, today):
    """Return the last day of the birthday period that today falls in, or None."""
    for year in (today.year - 1, today.year, today.year + 1):
        birthday = on(month, day, year)
        if abs(today - birthday) <= AROUND:
            return birthday + AROUND
    return None


def save(db, customer, form):
    """Save or remove the birthday. A new date can be chosen once a year."""
    month, day = form.get("month"), form.get("day")
    if month is None and day is None:
        db.execute("UPDATE customers SET birth_month = NULL, birth_day = NULL WHERE id = ?", (customer["id"],))
        return
    try:
        if type(month) is not int or type(day) is not int:
            raise ValueError
        date(2024, month, day)
    except ValueError:
        raise ValueError("Choose a valid day and month.") from None
    if (month, day) == (customer["birth_month"], customer["birth_day"]):
        return
    instant = int(time.time())
    if customer["birthday_set"] and instant - customer["birthday_set"] < CHANGE_SECONDS:
        raise ValueError("You can change your birthday once a year.")
    db.execute("UPDATE customers SET birth_month = ?, birth_day = ?, birthday_set = ? WHERE id = ?",
               (month, day, instant, customer["id"]))


def due(db, customer):
    """Return (dish id, expiry) once a year when the customer's birthday period is open, else None."""
    if not customer["birth_month"]:
        return None
    last = closing(customer["birth_month"], customer["birth_day"], datetime.now(operations.LOCAL_ZONE).date())
    if not last:
        return None
    menu = catalog.load(db)
    dessert = DESSERT if DESSERT in menu else next((key for key, item in menu.items() if item["category"] == "Desserts"), None)
    instant = int(time.time())
    # The update decides, so that two page loads at once give one gift.
    if not dessert or not db.execute("""UPDATE customers SET birthday_gift = ? WHERE id = ?
                                        AND (birthday_gift IS NULL OR birthday_gift < ?) RETURNING id""",
                                     (instant, customer["id"], instant - GIFT_SECONDS)).fetchone():
        return None
    return dessert, int(datetime.combine(last + timedelta(days=1), clock(), operations.LOCAL_ZONE).timestamp())
