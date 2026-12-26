"""The pizza of the month: a dish that can only be ordered in its own month.

Dishes in the category below are left out of the normal menu. The staff give each
month one of them, and the change of dish then happens by itself.
"""

from datetime import date, datetime, timedelta
from html import escape

import catalog
import migrations
import operations


CATEGORY = "Pizza of the month"
MONTHS_AHEAD = 6
FIRST = (("2027-01", "chanterelle"), ("2027-02", "smoked-salmon"))


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS monthly_pizzas (
                      month TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE)""")
    if migrations.once(db, "2026-12-first-monthly-pizzas"):
        known = catalog.load(db)
        db.executemany("INSERT INTO monthly_pizzas (month, item_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                       [entry for entry in FIRST if entry[1] in known])


def today():
    return datetime.now(operations.LOCAL_ZONE).date()


def key(day):
    return f"{day:%Y-%m}"


def following(day):
    """The first day of the next month."""
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)


def schedule(db, menu):
    """The dish of each month. A dish that was moved to another category no longer counts."""
    return {row["month"]: row["item_id"] for row in db.execute("SELECT month, item_id FROM monthly_pizzas ORDER BY month")
            if menu.get(row["item_id"], {}).get("category") == CATEGORY}


def offer(db, menu, day=None):
    """This month's dish, or the one that starts next month. None when neither month has a dish."""
    day = day or today()
    plan = schedule(db, menu)
    start = day.replace(day=1)
    if key(start) not in plan:
        start = following(start)
        if key(start) not in plan:
            return None
    item_id = plan[key(start)]
    after = following(start)
    while plan.get(key(after)) == item_id:
        after = following(after)
    return {"item_id": item_id, "active": start <= day, "starts": start.isoformat(),
            "until": (after - timedelta(days=1)).isoformat(),
            "next": plan.get(key(after)), "next_starts": after.isoformat()}


def listed(menu, current):
    """The dishes guests can see: the normal menu and the current pizza of the month."""
    return {item_id: item for item_id, item in menu.items()
            if item["category"] != CATEGORY or (current and current["item_id"] == item_id)}


def check(db, menu, items, pickup, day=None):
    """Refuse a pizza of the month that is ordered or collected outside its month."""
    chosen = {item["dish_id"] for item in items if menu[item["dish_id"]]["category"] == CATEGORY}
    if not chosen:
        return
    plan = schedule(db, menu)
    if chosen != {plan.get(key(day or today()))}:
        raise ValueError("This pizza of the month is not on the menu now. Review your cart.")
    if chosen != {plan.get(pickup[:7])}:
        raise ValueError("The pizza of the month can only be collected in its own month. Choose an earlier date.")


def months(day=None):
    start = (day or today()).replace(day=1)
    for _ in range(MONTHS_AHEAD):
        yield start
        start = following(start)


def save(db, form, day=None):
    menu = catalog.load(db)
    for start in months(day):
        month = key(start)
        item_id = form.get("month-" + month)
        if item_id is None:
            continue
        if item_id != "none" and menu.get(item_id, {}).get("category") != CATEGORY:
            raise ValueError("Choose a dish from the Pizza of the month category.")
        db.execute("DELETE FROM monthly_pizzas WHERE month = ?", (month,))
        if item_id != "none":
            db.execute("INSERT INTO monthly_pizzas (month, item_id) VALUES (?, ?)", (month, item_id))


def admin_form(db, token, menu):
    plan = schedule(db, menu)
    dishes = [(item_id, item["name"]) for item_id, item in menu.items() if item["category"] == CATEGORY]
    rows = "".join(
        f"""<label><span class="month-name"><span>{start:%B}</span> <span data-user-content>{start.year}</span></span><select name="month-{key(start)}">
          <option value="none">No pizza this month</option>{"".join(
              f'<option value="{item_id}"{" selected" if plan.get(key(start)) == item_id else ""} data-user-content>{escape(name)}</option>'
              for item_id, name in dishes)}</select></label>"""
        for start in months())
    return f"""<details class="menu-create-card monthly-admin" id="monthly-admin"><summary>Plan the pizza of the month</summary>
      <form method="post" action="/admin/menu-monthly#menu-admin">{token}
        <p class="field-help">Add the pizza as a dish in the category Pizza of the month. It is shown and sold only in the months you choose here.</p>
        <div class="service-fields">{rows}</div>
        <button>Save months</button>
      </form>
    </details>"""
