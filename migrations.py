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
    for table, name, definition in FOREIGN_KEYS:
        add_constraint(db, table, name, definition)
