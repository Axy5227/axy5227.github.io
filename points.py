"""Loyalty points and their append-only history. customers.points holds the balance."""

# One point for every WORTH dong of food, and COST points buy VALUE dong off an order.
WORTH, COST, VALUE = 10000, 100, 50000


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS point_events (
            id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            event_key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('order', 'exchange')),
            change INTEGER NOT NULL CHECK (change <> 0), balance INTEGER NOT NULL CHECK (balance >= 0),
            order_ref TEXT REFERENCES orders(reference) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS point_events_by_customer ON point_events(customer_id, id);
    """)


def add(db, customer_id, key, kind, change, reference=None):
    """Change the balance once per key. Return False when the key is used or the points do not suffice."""
    if db.execute("SELECT 1 FROM point_events WHERE event_key = ?", (key,)).fetchone():
        return False
    row = db.execute("UPDATE customers SET points = points + ? WHERE id = ? AND points + ? >= 0 RETURNING points",
                     (change, customer_id, change)).fetchone()
    if not row:
        return False
    db.execute("INSERT INTO point_events (customer_id, event_key, kind, change, balance, order_ref) VALUES (?, ?, ?, ?, ?, ?)",
               (customer_id, key, kind, change, row["points"], reference))
    return True


def earn(db, reference):
    """Give points for a picked up order: what the food cost after the discount, without delivery."""
    order = db.execute("SELECT customer_id, total - delivery_fee AS food FROM orders WHERE reference = ?",
                       (reference,)).fetchone()
    earned = order["food"] // WORTH
    if order["customer_id"] and earned:
        add(db, order["customer_id"], "order:" + reference, "order", earned, reference)


def history(db, customer_id):
    return [dict(row) for row in db.execute("""SELECT kind, change, order_ref, created FROM point_events
                                               WHERE customer_id = ? ORDER BY id DESC LIMIT 10""", (customer_id,))]
