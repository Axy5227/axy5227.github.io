"""Home delivery: settings, address checks and how a delivery order is shown.

The kitchen works to the same pickup time as for collection. The driver then
needs DELIVERY minutes, so the guest sees the pickup time plus that travel time.
"""

from datetime import datetime, timedelta
from html import escape

DEFAULTS = {"delivery_enabled": 1, "delivery_fee": 30000, "delivery_minimum": 200000, "delivery_minutes": 25}
LABELS = {
    "pickup": {"card": "Card at pickup", "cash": "Cash at pickup"},
    "delivery": {"card": "Card on delivery", "cash": "Cash on delivery"},
}


def initialize(db):
    settings_columns = db.columns("shop_settings")
    for column, value in DEFAULTS.items():
        if column not in settings_columns:
            db.execute(f"ALTER TABLE shop_settings ADD COLUMN {column} INTEGER NOT NULL DEFAULT {value}")
    order_columns = db.columns("orders")
    if "fulfilment" not in order_columns:
        db.execute("ALTER TABLE orders ADD COLUMN fulfilment TEXT NOT NULL DEFAULT 'pickup'")
    if "delivery_address" not in order_columns:
        db.execute("ALTER TABLE orders ADD COLUMN delivery_address TEXT")
    if "delivery_fee" not in order_columns:
        db.execute("ALTER TABLE orders ADD COLUMN delivery_fee INTEGER NOT NULL DEFAULT 0")


def settings(db):
    row = db.execute("SELECT " + ", ".join(DEFAULTS) + " FROM shop_settings WHERE id = 1").fetchone()
    return {"enabled": bool(row["delivery_enabled"]), "fee": row["delivery_fee"],
            "minimum": row["delivery_minimum"], "minutes": row["delivery_minutes"]}


def whole_number(form, name, low, high, message):
    value = form.get(name, "").strip()
    if not value.isascii() or not value.isdecimal() or not low <= int(value) <= high:
        raise ValueError(message)
    return int(value)


def update(db, form):
    fee = whole_number(form, "fee", 0, 500000, "Enter a delivery fee from 0 to 500,000 VND.")
    minimum = whole_number(form, "minimum", 0, 5000000, "Enter a minimum order from 0 to 5,000,000 VND.")
    minutes = whole_number(form, "minutes", 5, 120, "Enter a delivery time from 5 to 120 minutes.")
    db.execute("""UPDATE shop_settings SET delivery_enabled = ?, delivery_fee = ?, delivery_minimum = ?,
                  delivery_minutes = ? WHERE id = 1""", (form.get("enabled") == "1", fee, minimum, minutes))


def check(payload, config, items_total):
    """Return (fulfilment, address, fee) for an order, or raise ValueError with a message for the guest."""
    fulfilment = payload.get("fulfilment", "pickup")
    if fulfilment == "pickup":
        return "pickup", None, 0
    if fulfilment != "delivery":
        raise TypeError
    if not config["enabled"]:
        raise ValueError("Delivery is not available right now. Choose pickup instead.")
    address = payload.get("delivery_address", "")
    if not isinstance(address, str):
        raise TypeError
    address = " ".join(address.split())
    if not 8 <= len(address) <= 200:
        raise ValueError("Enter the delivery address with street, number and district.")
    if items_total < config["minimum"]:
        raise ValueError("Delivery needs an order of at least {amount}.".replace("{amount}", money(config["minimum"])))
    return "delivery", address, config["fee"]


def money(amount):
    return f"{amount:,} VND".replace(",", ".")


def arrival(pickup_at, minutes):
    return (datetime.fromisoformat(pickup_at) + timedelta(minutes=minutes)).isoformat()


def admin_form(config, token):
    checked = " checked" if config["enabled"] else ""
    return f"""<h3>Delivery</h3>
        <p class="field-help">Guests can choose delivery at checkout. The fee is added to the order and the minimum applies to the food before the fee. The delivery time is added to the kitchen's pickup time.</p>
        <form method="post" action="/admin/delivery">{token}
          <label class="admin-check"><input type="checkbox" name="enabled" value="1"{checked}> Offer delivery</label>
          <div class="service-fields">
            <label>Delivery fee in VND <input name="fee" type="number" min="0" max="500000" step="1000" value="{config["fee"]}" required></label>
            <label>Minimum order in VND <input name="minimum" type="number" min="0" max="5000000" step="1000" value="{config["minimum"]}" required></label>
            <label>Delivery time in minutes <input name="minutes" type="number" min="5" max="120" value="{config["minutes"]}" required></label>
          </div>
          <button>Save delivery settings</button>
        </form>"""


def order_lines(order):
    """Admin and receipt lines for a delivery order: address and fee."""
    if order["fulfilment"] != "delivery":
        return ""
    return (f'<p class="order-delivery"><strong>Delivery</strong> · <span data-user-content>{escape(order["delivery_address"])}</span></p>'
            f'<p class="field-help"><span>Delivery fee</span> {money(order["delivery_fee"])}</p>')
