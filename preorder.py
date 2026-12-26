"""Dishes that must be ordered ahead, such as the dough kit, with a limit for each day.

A rule belongs to a dish. The kits of a day are counted by the pickup date of the orders,
so nothing has to be reset at night.
"""

from datetime import timedelta
from html import escape
import json

import bookings
import catalog
import gifts
import migrations
import operations


KIT = "dough-kit"
FIRST = ((KIT, 1, 10),)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS dish_rules (
                      item_id TEXT PRIMARY KEY REFERENCES menu_items(id) ON DELETE CASCADE,
                      days_ahead INTEGER NOT NULL CHECK (days_ahead BETWEEN 1 AND 6),
                      daily_limit INTEGER NOT NULL CHECK (daily_limit > 0))""")
    if migrations.once(db, "2026-12-dough-kit"):
        known = catalog.load(db)
        db.executemany("INSERT INTO dish_rules (item_id, days_ahead, daily_limit) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                       [rule for rule in FIRST if rule[0] in known])


def today():
    return bookings.now().date()


def rules(db):
    return {row["item_id"]: row for row in db.execute("SELECT * FROM dish_rules")}


def ordered(db, start):
    """How many of each dish are ordered for each day from start: {(dish, "2027-01-05"): 3}."""
    counts = {}
    for row in db.execute("""SELECT items, pickup_at FROM orders WHERE pickup_at >= ? AND status <> 'cancelled'
                             AND (payment NOT IN ('demo', 'qr') OR paid = 1 OR created >= ?)""",
                          (start.isoformat(), operations.demo_payment_cutoff())):
        for item in json.loads(row["items"]):
            key = item.get("dish_id"), row["pickup_at"][:10]
            counts[key] = counts.get(key, 0) + item["quantity"]
    return counts


def offers(db):
    """For each dish with a rule: the first pickup day and how many are left on each day."""
    active, day = rules(db), today()
    if not active:
        return {}
    counts = ordered(db, day)
    days = [day + timedelta(days=offset) for offset in range(operations.PICKUP_DAYS)]
    return {item_id: {"first": (day + timedelta(days=rule["days_ahead"])).isoformat(), "limit": rule["daily_limit"],
                      "left": {str(entry): max(0, rule["daily_limit"] - counts.get((item_id, str(entry)), 0))
                               for entry in days[rule["days_ahead"]:]}}
            for item_id, rule in active.items()}


def check(db, items, pickup):
    """Refuse an order that is collected too early, or that has more than the kitchen can make that day."""
    current = offers(db)
    wanted = {}
    for item in items:
        if item["dish_id"] in current:
            wanted[item["dish_id"]] = wanted.get(item["dish_id"], 0) + item["quantity"]
    for item_id, quantity in wanted.items():
        offer = current[item_id]
        if pickup[:10] < offer["first"]:
            raise ValueError("The dough kit must be ordered ahead. Choose a later pickup date."
                             if item_id == KIT else "A dish in your cart must be ordered ahead. Choose a later pickup date.")
        if quantity > offer["left"].get(pickup[:10], offer["limit"]):
            raise ValueError("We cannot make that many for this date. Choose another date or a smaller number.")


def save(db, form):
    item_id = form.get("item", "")
    if item_id not in catalog.load(db):
        raise ValueError("Invalid menu item.")
    if form.get("action") == "remove":
        db.execute("DELETE FROM dish_rules WHERE item_id = ?", (item_id,))
        return
    try:
        days, limit = bookings.integer(form.get("days", ""), 1, 6), bookings.integer(form.get("limit", ""), 1, 200)
    except ValueError:
        raise ValueError("Enter 1 to 6 days ahead and 1 to 200 a day.") from None
    db.execute("""INSERT INTO dish_rules (item_id, days_ahead, daily_limit) VALUES (?, ?, ?) ON CONFLICT (item_id)
                  DO UPDATE SET days_ahead = excluded.days_ahead, daily_limit = excluded.daily_limit""", (item_id, days, limit))


def admin_form(db, token, menu):
    active = rules(db)

    def fields(item, days, limit):
        return f"""<form method="post" action="/admin/menu-preorder#menu-admin">{token}{item}
          <div class="service-fields"><label>Days ahead<input name="days" type="number" min="1" max="6" value="{days}" required></label>
            <label>Most a day<input name="limit" type="number" min="1" max="200" value="{limit}" required></label></div>
          <button name="action" value="save">Save</button>"""

    saved = "".join(f'<h3 data-user-content>{escape(menu[key]["name"])}</h3>'
                    + fields(f'<input type="hidden" name="item" value="{key}">', rule["days_ahead"], rule["daily_limit"])
                    + '<button class="secondary" name="action" value="remove" formnovalidate>Sell it without ordering ahead</button></form>'
                    for key, rule in active.items() if key in menu)
    choices = "".join(f'<option value="{key}" data-user-content>{escape(item["name"])}</option>'
                      for key, item in menu.items() if key not in active)
    return f"""<details class="menu-create-card monthly-admin" id="preorder-admin"><summary>Dishes to order ahead</summary>
      <p class="field-help">Guests can only choose a pickup date with enough left. The number is counted for each pickup date.</p>
      {saved}<h3>Add a dish</h3>{fields(f'<label><span id="preorder-dish">Dish</span><select name="item" aria-labelledby="preorder-dish">{choices}</select></label>', 1, 10)}</form>
    </details>"""


def facts(db, menu):
    lines = []
    for item_id, offer in offers(db).items():
        if item_id in menu:
            days = ", ".join(f"{day}: {number}" for day, number in offer["left"].items())
            lines.append(f"- {menu[item_id]['name']}: earliest pickup {offer['first']}. Left for each date, if we are open: {days}")
    return "\n".join(["MUST BE ORDERED AHEAD (in the normal cart on the front page, with a scheduled pickup):", *lines]) if lines else ""


OVEN = (
    "Take the dough balls out of the fridge two to three hours before you bake, and leave them covered.",
    "Put a baking stone, a steel or an upside-down tray in the oven. Heat the oven as hot as it goes for at least 45 minutes.",
    "Dust the table with flour. Press the dough from the middle out, and leave a finger's width of rim. Do not use a rolling pin.",
    "Spread two or three spoonfuls of tomato sauce, and add your cheese and toppings.",
    "Slide the pizza onto the hot stone, and bake it for 6 to 9 minutes, until the rim is brown in spots.",
)
PAN = (
    "Take the dough out of the fridge in the same way, and heat the oven grill.",
    "Heat a dry, heavy frying pan that can go in the oven until it is very hot.",
    "Lay the stretched dough in the pan, and add sauce, cheese and toppings while the base browns for 2 to 3 minutes.",
    "Move the pan under the grill for 2 to 4 minutes. Stay by the oven, because it goes fast.",
)


def page(menu):
    kit = menu.get(KIT)
    order = (f"""<div class="offer-order"><strong data-user-content>{gifts.money(kit["price"])}</strong>
          <a class="button primary" href="/#{KIT}">Order the kit</a></div>""" if kit else "")
    oven, pan = ("".join(f"<li>{step}</li>" for step in steps) for steps in (OVEN, PAN))
    return f"""<div class="offer-page"><h1>Dough kit</h1>
      <p class="offer-lead">Our 48-hour dough, ready for your own kitchen. Order it with the rest of your food, and collect everything together.</p>
      <div class="offer-columns">
        <div><img src="/dough-kit.webp" width="1080" height="720" alt="Balls of pizza dough on a stone table"></div>
        <section><h2>In the box</h2>
          <ul class="offer-list"><li>Two balls of dough, for two pizzas</li><li>Tomato sauce for both</li><li>Flour for the table</li><li>This recipe</li></ul>
          <p>You add the cheese and the toppings. Keep the dough in the fridge, and bake it within two days.</p>
          <p class="field-help">The dough contains wheat.</p>{order}</section>
      </div>
      <div class="offer-columns recipes">
        <section><h2>In the oven</h2><ol class="offer-steps">{oven}</ol></section>
        <section><h2>In a frying pan</h2><ol class="offer-steps">{pan}</ol></section>
      </div></div>"""
