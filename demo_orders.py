"""Fictional pickup orders, so the demo's kitchen queue looks like a busy evening."""

from datetime import datetime, timedelta, timezone
import json
import random
import secrets

import catalog
import menu_options
import operations


PAST_DAYS = 2
KEEP_DAYS = 7
PREFIX = "demo-order-v1-"
NAMES = (
    "Minh Anh", "Bảo Ngọc", "Gia Huy", "Thanh Hà", "An Nhiên", "Quang Phúc", "Khánh Linh", "Hoàng Nam",
    "Thu Trang", "Đức Anh", "Mai Phương", "Tuấn Kiệt", "Ngọc Hân", "Văn Long", "Hải Yến", "Phương Thảo",
    "Trung Hiếu", "Lan Chi", "Thùy Dung", "Nhật Minh", "Mads Nielsen", "Sofie Hansen", "Emma Larsen",
    "Lucas Berg", "Oliver Smith", "Chloé Martin", "Jonas Weber", "Yuki Tanaka", "Sarah Johnson", "Marco Rossi",
)
# (cart line, weight). A cart line is a menu variant as the storefront sends it.
LINES = (
    ("margherita.regular.none", 14), ("margherita.large.mozzarella", 5), ("margherita.regular.none.no-basil", 3),
    ("diavola.regular.none", 11), ("diavola.large.none", 5), ("funghi.regular.mushrooms", 6),
    ("prosciutto.regular.none", 6), ("prosciutto.regular.none.no-rocket", 3), ("garden.regular.none", 6),
    ("marinara.regular.none", 3), ("salsiccia.large.none", 4), ("four-cheese.regular.none", 5),
    ("smoked-chicken.regular.none", 5), ("potato-leek.regular.none", 3),
    ("pizza-deal.diavola.lemon", 6), ("pizza-deal.margherita.water", 6),
    ("pizza-for-two.margherita.funghi.peach.water", 5), ("family-pizza-box.margherita.diavola.garden.lemon.water", 3),
    ("focaccia.oil", 5), ("arancini", 4), ("warm-olives", 3), ("buratta", 3),
    ("salad.aside.no-cucumber", 2), ("chicken-caesar.mixed", 3), ("penne-arrabbiata.extra", 3), ("beef-ragu", 3),
    ("cola.cola-zero", 5), ("cola.cola", 4), ("peach-tea", 4), ("limonata", 4), ("vietnamese-coffee", 3),
    ("tiramisu", 4), ("gelato.dark-chocolate", 2), ("chocolate-brownie", 2),
)
NOTES = ("", "", "", "", "", "", "Please cut the pizza into 8 slices.", "Extra napkins, please.",
         "I will come by motorbike, please call when ready.", "Not too spicy, please.", "Birthday order 🎉")
PAYMENTS = (("card", 38), ("cash", 22), ("demo", 22), ("qr", 12), ("gift", 6))


def demand(minute, weekend):
    """Orders expected per 15 minutes at this time of day."""
    if 11 * 60 + 30 <= minute <= 13 * 60 + 15:
        level = 1.1
    elif 17 * 60 + 30 <= minute <= 20 * 60 + 30:
        level = 1.7
    else:
        level = .35
    return level * (1.25 if weekend else 1)


def day_plan(day, config):
    """Return the same orders for a day every time: pickup time, cart lines, name, note, payment, chance."""
    rng = random.Random(f"nordic-napels-orders:{day.isoformat()}")
    midnight = datetime.combine(day, datetime.min.time(), operations.LOCAL_ZONE)
    hours = operations.hours_for(config, midnight)
    if not hours:
        return []
    opening, closing = (int(value[:2]) * 60 + int(value[3:]) for value in hours)
    lines, line_weights = zip(*LINES)
    methods, method_weights = zip(*PAYMENTS)
    names = rng.sample(NAMES, len(NAMES))
    plan = []
    for minute in range(opening + 30, closing - 14, operations.PICKUP_INTERVAL):
        level = demand(minute, day.weekday() >= 4)
        # Leave room for real guests: never more than half a slot's capacity.
        count = min(int(level) + (rng.random() < level % 1), max(1, config["capacity"] // 2))
        for _ in range(count):
            cart = {}
            for line in rng.choices(lines, line_weights, k=rng.choice((1, 1, 2, 2, 2, 3, 3, 4))):
                cart[line] = min(cart.get(line, 0) + rng.choice((1, 1, 1, 2)), 4)
            plan.append((midnight + timedelta(minutes=minute), cart, names[len(plan) % len(names)],
                         rng.choice(NOTES), rng.choices(methods, method_weights)[0], rng.random(),
                         rng.choice((0, 0, 0, 30, 60, 120))))
    return plan


def status_for(pickup, instant, chance):
    if pickup + timedelta(minutes=20) <= instant:
        return "cancelled" if chance < .05 else "completed"
    if pickup <= instant + timedelta(minutes=5):
        return "ready"
    if pickup <= instant + timedelta(minutes=25):
        return "accepted"
    return "new"


def refresh(db, now=None):
    """Add fictional orders from the last two days until closing today.

    Orders have fixed request ids, so repeated calls add nothing twice. Orders
    placed later than now are not added yet. Old demo orders are removed after a week.
    """
    instant = (now or datetime.now(timezone.utc)).astimezone(operations.LOCAL_ZONE)
    config = operations.settings(db)
    menu = catalog.load(db)
    oldest = (instant - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    db.execute("DELETE FROM orders WHERE request_id LIKE ? AND pickup_at < ?", (PREFIX + "%", oldest))
    db.execute("""UPDATE orders SET status = 'completed', paid = 1 WHERE request_id LIKE ? AND status IN ('new', 'accepted', 'ready')
                  AND pickup_at < ?""", (PREFIX + "%", (instant - timedelta(minutes=20)).isoformat(timespec="seconds")))
    existing = {row[0] for row in db.execute("SELECT request_id FROM orders WHERE request_id LIKE ?", (PREFIX + "%",))}
    values = []
    for offset in range(-PAST_DAYS, 1):
        day = instant.date() + timedelta(days=offset)
        for index, (pickup, cart, name, note, method, chance, ahead) in enumerate(day_plan(day, config)):
            key = f"{PREFIX}{day.isoformat()}-{index:03d}"
            # Most guests order for as soon as possible; some book a pickup ahead.
            placed = pickup - timedelta(minutes=config["lead"] + ahead + int(chance * 10))
            if key in existing or placed > instant:
                continue
            try:
                items = [menu_options.resolve(menu, line, count) for line, count in cart.items()]
            except (ValueError, KeyError):
                continue
            total = sum(item["price"] * item["quantity"] for item in items)
            payment, gift = ("card", total if chance < .5 else min(total, 200_000)) if method == "gift" else (method, 0)
            status = status_for(pickup, instant, chance)
            # Demo and QR are paid online at once; card and cash when the guest picks up.
            paid = payment in ("demo", "qr") or status == "completed"
            values.append((secrets.token_hex(5).upper(), key, name, "", note, json.dumps(items, ensure_ascii=False),
                           total, status, placed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                           payment, int(paid), pickup.isoformat(timespec="seconds"),
                           secrets.token_hex(24), gift))
    db.executemany("""INSERT INTO orders (reference, request_id, name, phone, note, items, total, status, created,
                      payment, paid, pickup_at, receipt_token, gift_amount)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (request_id) DO NOTHING""", values)
    return len(values)
