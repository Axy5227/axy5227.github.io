"""One-time data migrations and Postgres constraints.

Each data migration runs once and is recorded in schema_migrations, so a
restart does not repeat it. Constraints are added only on Postgres; SQLite
cannot add them to existing tables and is only used by the offline tests.
"""

import psycopg


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                      name TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")


def once(db, name):
    """Record the migration and return True the first time it is seen."""
    return db.execute("INSERT INTO schema_migrations (name) VALUES (?) ON CONFLICT (name) DO NOTHING",
                      (name,)).rowcount == 1


def has_constraint(db, table, name):
    return db.execute("""SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
                         JOIN pg_namespace n ON n.oid = t.relnamespace
                         WHERE n.nspname = current_schema() AND t.relname = ? AND c.conname = ?""",
                      (table, name)).fetchone() is not None


def add_constraint(db, table, name, definition):
    """Add a named constraint on Postgres. A failure is logged and the app starts without it."""
    if not db.postgres or has_constraint(db, table, name):
        return False
    try:
        with db.connection.transaction():
            db.connection.execute(f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" {definition}')
    except psycopg.Error as error:
        print(f"[nordic-napels] could not add {name}: {type(error).__name__}: {error}", flush=True)
        return False
    return True


FOREIGN_KEYS = (
    # The gift card is debited just before its order is inserted, so these wait for the commit.
    ("gift_events", "gift_events_order_ref_fkey",
     "FOREIGN KEY (order_ref) REFERENCES orders(reference) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED"),
    ("checkout_profile_pending", "checkout_profile_pending_reference_fkey",
     "FOREIGN KEY (reference) REFERENCES orders(reference) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED"),
    ("sold_out", "sold_out_item_id_fkey", "FOREIGN KEY (item_id) REFERENCES menu_items(id) ON DELETE CASCADE"),
    ("allergen_reviews", "allergen_reviews_item_id_fkey",
     "FOREIGN KEY (item_id) REFERENCES menu_items(id) ON DELETE CASCADE"),
    ("demo_allergen_reviews", "demo_allergen_reviews_item_id_fkey",
     "FOREIGN KEY (item_id) REFERENCES menu_items(id) ON DELETE CASCADE"),
)


def one_of(column, *values):
    return f"CHECK ({column} IN ({', '.join(repr(value) for value in values)}))"


def flag(column):
    return one_of(column, 0, 1)


# Times are still stored as text. Until they become timestamptz, the database
# at least refuses text that is not an ISO date and time.
DATE = r"^\d{4}-\d{2}-\d{2}"
TIMESTAMP_COLUMNS = (
    ("orders", "created"), ("orders", "pickup_at"), ("bookings", "starts_at"), ("bookings", "ends_at"),
    ("customers", "created"), ("customers", "verified_at"), ("consent_events", "created"),
    ("gift_cards", "created"), ("gift_events", "created"), ("point_events", "created"), ("rewards", "created"),
    ("newsletters", "created"), ("staff", "created"), ("allergen_reviews", "reviewed_at"),
)


def timestamp(column):
    return rf"CHECK ({column} ~ '{DATE}[ T]\d{{2}}:\d{{2}}')"


# The database refuses values the app does not know, instead of trusting every
# code path to remember them. Staff roles are left open: staff management with
# more roles is the next planned step.
CHECKS = (
    ("orders", "orders_status_check", one_of("status", "new", "accepted", "ready", "completed", "cancelled")),
    ("orders", "orders_payment_check", one_of("payment", "card", "cash", "online", "demo", "qr")),
    ("orders", "orders_fulfilment_check", one_of("fulfilment", "pickup", "delivery")),
    ("orders", "orders_paid_check", flag("paid")),
    ("orders", "orders_money_check", "CHECK (total >= 0 AND gift_amount >= 0 AND delivery_fee >= 0)"),
    ("orders", "orders_delivery_address_check", "CHECK (fulfilment = 'delivery' OR delivery_address IS NULL "
                                                "OR delivery_address = '')"),
    ("bookings", "bookings_status_check", one_of("status", "confirmed", "seated", "completed", "cancelled", "no_show")),
    ("bookings", "bookings_guests_check", "CHECK (guests > 0)"),
    ("bookings", "bookings_is_demo_check", flag("is_demo")),
    ("booking_tables", "booking_tables_active_check", flag("active")),
    ("booking_tables", "booking_tables_time_check", "CHECK (starts_at < ends_at)"),
    ("booking_settings", "booking_settings_enabled_check", flag("enabled")),
    ("booking_settings", "booking_settings_limits_check", "CHECK (seats > 0 AND max_party > 0)"),
    ("shop_settings", "shop_settings_paused_check", flag("paused")),
    ("shop_settings", "shop_settings_delivery_enabled_check", flag("delivery_enabled")),
    ("shop_settings", "shop_settings_limits_check",
     "CHECK (lead > 0 AND capacity > 0 AND delivery_fee >= 0 AND delivery_minimum >= 0 AND delivery_minutes > 0)"),
    ("menu_items", "menu_items_is_custom_check", flag("is_custom")),
    ("option_choices", "option_choices_price_check", "CHECK (price >= 0)"),
    ("staff", "staff_active_check", flag("active")),
    ("showcase_photos", "showcase_photos_visible_check", flag("visible")),
    ("showcase_reviews", "showcase_reviews_visible_check", flag("visible")),
    ("showcase_reviews", "showcase_reviews_rating_check", "CHECK (rating IS NULL OR rating BETWEEN 1 AND 5)"),
    ("special_hours", "special_hours_date_check", rf"CHECK (date ~ '{DATE}$')"),
    ("special_hours", "special_hours_clock_check",
     r"CHECK ((opens IS NULL AND closes IS NULL) OR (opens ~ '^\d{2}:\d{2}$' AND closes ~ '^\d{2}:\d{2}$' AND opens < closes))"),
    *((table, f"{table}_{column}_format_check", timestamp(column)) for table, column in TIMESTAMP_COLUMNS),
)


def rename_arancini(db):
    """Mushroom Arancini became Arancini al ragù. Leave the dish alone if staff already changed it.

    The kitchen's allergen approval covers the name and description, so the new
    text makes it stale and the dish needs a fresh approval. The simulated
    example is removed so staff can load the ragù version.
    """
    renamed = db.execute("""UPDATE menu_items SET name = ?, description = ? WHERE id = 'arancini' AND name = ?""",
                         ("Arancini al ragù", "Three crisp risotto balls filled with slow-cooked beef ragù and mozzarella, "
                          "served with tomato dip.", "Mushroom Arancini")).rowcount
    if renamed:
        db.execute("DELETE FROM demo_allergen_reviews WHERE item_id = 'arancini' AND option_key = ''")


def apply(db):
    """Run the data fixes, then add the foreign keys the schema was missing."""
    if once(db, "2026-12-paid-at-pickup"):
        # Card and cash are paid at the counter, so a picked-up order has been paid.
        db.execute("UPDATE orders SET paid = 1 WHERE status = 'completed' AND payment IN ('card', 'cash') AND paid = 0")
    if db.postgres and once(db, "2026-12-gift-order-ref-null"):
        # An empty text is not an order number: use NULL so the foreign key can check the rest.
        db.execute("ALTER TABLE gift_events ALTER COLUMN order_ref DROP NOT NULL")
        db.execute("ALTER TABLE gift_events ALTER COLUMN order_ref DROP DEFAULT")
        db.execute("UPDATE gift_events SET order_ref = NULL WHERE order_ref = ''")
    if once(db, "2026-12-arancini-al-ragu"):
        rename_arancini(db)
    for table, name, definition in FOREIGN_KEYS + CHECKS:
        add_constraint(db, table, name, definition)
