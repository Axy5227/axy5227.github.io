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
DOUGH = "dough-ball"


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS dish_rules (
                      item_id TEXT PRIMARY KEY REFERENCES menu_items(id) ON DELETE CASCADE,
                      days_ahead INTEGER NOT NULL CHECK (days_ahead BETWEEN 1 AND 6),
                      daily_limit INTEGER NOT NULL CHECK (daily_limit > 0))""")
    if migrations.once(db, "2026-12-dough-kit"):
        first_rule(db, KIT, 1, 10)
    if migrations.once(db, "2026-12-dough-kit-for-six"):
        fill_the_kit(db)
    if migrations.once(db, "2026-12-dough-alone"):
        first_rule(db, DOUGH, 1, 60)


def first_rule(db, item_id, days_ahead, daily_limit):
    if item_id in catalog.load(db):
        db.execute("INSERT INTO dish_rules (item_id, days_ahead, daily_limit) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                   (item_id, days_ahead, daily_limit))


def fill_the_kit(db):
    """The first kit had only dough and sauce for two. Change it, unless staff already did."""
    if db.execute("""UPDATE menu_items SET name = ?, description = ?, price = 450000, details = ? WHERE id = ? AND name = ?
                     AND price = 149000""",
                  ("Dough Kit for Six Pizzas", "Six balls of our 48-hour dough, tomato sauce, mozzarella and pepperoni, "
                   "with flour and a recipe for your own oven.",
                   json.dumps({"servings": "Makes 6 pizzas", "generated_photo": True}), KIT, "Dough Kit for Two")).rowcount:
        db.executemany("""INSERT INTO menu_item_allergens (item_id, allergen, position) VALUES (?, ?, ?)
                          ON CONFLICT DO NOTHING""", [(KIT, "Milk", 1), (KIT, "Sulphites", 2)])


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
    "Spread two or three spoonfuls of tomato sauce, and add mozzarella and pepperoni.",
    "Slide the pizza onto the hot stone, and bake it for 6 to 9 minutes, until the rim is brown in spots.",
)


PIZZAS = 6
PHOTO = ('<img src="/dough-kit.webp" width="1200" height="1168" loading="lazy" decoding="async" '
         'alt="Six balls of pizza dough, tomato sauce, mozzarella and pepperoni">')


def numbers(db, kit):
    """The figures that sell the kit. They follow the price and the daily limit in admin."""
    rule = rules(db).get(KIT)
    figures = [(PIZZAS, "pizzas in one box"), (gifts.money(kit["price"] // PIZZAS), "per pizza")]
    if rule:
        figures.append((rule["daily_limit"], "kits a day"))
    return '<ul class="kit-numbers">' + "".join(
        f"<li><strong data-user-content>{figure}</strong> <span>{label}</span></li>" for figure, label in figures) + "</ul>"


def feature(db):
    """The kit on the front page. Nothing when the dish has been removed from the menu."""
    menu = catalog.load(db)
    kit, dough = menu.get(KIT), menu.get(DOUGH)
    if not kit:
        return ""
    alone = (f"""<p class="kit-alone"><a href="/dough-kit#dough">Or buy only the dough</a>
            <span data-user-content>{gifts.money(dough["price"])}</span> <span>per ball</span></p>""" if dough else "")
    return f"""<div class="kit-feature">
        <a href="/dough-kit" tabindex="-1" aria-hidden="true">{PHOTO}</a>
        <div><h3>Pizza night at home</h3>
          <p>Our dough, our sauce, mozzarella and pepperoni in one box. You bring the oven, and dinner is ready in minutes.</p>
          {numbers(db, kit)}
          <div class="offer-order"><strong data-user-content>{gifts.money(kit["price"])}</strong><a class="button secondary" href="/dough-kit">See the kit</a></div>
          {alone}
        </div></div>"""


def page(db):
    menu = catalog.load(db)
    kit, dough = menu.get(KIT), menu.get(DOUGH)
    order = (f"""{numbers(db, kit)}<div class="offer-order"><strong data-user-content>{gifts.money(kit["price"])}</strong>
          <a class="button primary" href="/#{KIT}">Order the kit</a></div>
          <p class="field-help">Order it a day ahead, and collect it with the rest of your food.</p>""" if kit else "")
    alone = (f"""<section class="offer-columns dough-alone" id="dough">
        <div><h2>Only the dough</h2>
          <p>Already have your own sauce and toppings? Buy the dough by the ball. One ball makes one pizza.</p>
          <div class="offer-order"><strong data-user-content>{gifts.money(dough["price"])}</strong> <span>per ball</span>
            <a class="button secondary" href="/#{DOUGH}">Order dough</a></div>
          <p class="field-help">Order it a day ahead. Contains wheat.</p></div>
        <div><img src="/dough-balls.webp" width="1080" height="720" loading="lazy" decoding="async" alt="Six balls of pizza dough"></div>
      </section>""" if dough else "")
    steps = "".join(f"<li>{step}</li>" for step in OVEN)
    return f"""<div class="offer-page">
      <div class="offer-columns kit-hero">
        <div>{PHOTO.replace(' loading="lazy"', "")}</div>
        <section><h1>Pizza night at home</h1>
          <p class="offer-lead">Six pizzas with the same dough we bake in the restaurant. Everything is in the box, so you can go straight to the fun part.</p>
          {order}</section>
      </div>
      <section class="kit-contents"><h2>In the box</h2>
        <ul><li><strong>Six balls of dough</strong> <span>Cold-fermented for 48 hours</span></li>
          <li><strong>Tomato sauce</strong> <span>Enough for all six pizzas</span></li>
          <li><strong>Mozzarella</strong> <span>Melts evenly in a home oven</span></li>
          <li><strong>Pepperoni</strong> <span>Sliced and ready to use</span></li></ul>
        <p>You also get flour for the table and this recipe. Keep everything in the fridge, and bake within two days.</p>
        <p class="field-help">Contains wheat, milk and sulphites.</p></section>
      {alone}
      <section class="kit-recipe"><h2>How to bake it</h2><ol class="offer-steps">{steps}</ol></section>
      </div>"""
