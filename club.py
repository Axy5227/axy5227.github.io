"""Customer accounts and the rewards that belong to them.

A reward is tied to an account, so there is no code to share or guess. It is
available until an order reserves it and used once that order is picked up.
"""


def initialize(db):
    # email is the address as entered; email_key is the form that must be unique.
    # A used reward outlives a deleted account, so its phone number cannot claim another welcome reward.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY, email TEXT NOT NULL, email_key TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, phone TEXT, salt BLOB NOT NULL, digest BLOB NOT NULL,
            language TEXT NOT NULL DEFAULT 'en', verified_at TEXT,
            birth_month INTEGER CHECK (birth_month BETWEEN 1 AND 12),
            birth_day INTEGER CHECK (birth_day BETWEEN 1 AND 31),
            last_seen INTEGER NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS customer_sessions (
            token TEXT PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS customer_sessions_by_customer ON customer_sessions(customer_id);
        CREATE TABLE IF NOT EXISTS rewards (
            id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
            source TEXT NOT NULL CHECK (source IN ('welcome', 'wheel', 'points', 'birthday')),
            kind TEXT NOT NULL CHECK (kind IN ('percent', 'amount', 'item')),
            value INTEGER NOT NULL CHECK (value > 0 AND (kind <> 'percent' OR value <= 100)),
            item_id TEXT, minimum INTEGER NOT NULL DEFAULT 0 CHECK (minimum >= 0),
            maximum INTEGER CHECK (maximum > 0), expires INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'reserved', 'used')),
            order_ref TEXT REFERENCES orders(reference) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
            phone_key TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS rewards_by_order ON rewards(order_ref);
        CREATE INDEX IF NOT EXISTS rewards_by_customer ON rewards(customer_id);
        CREATE UNIQUE INDEX IF NOT EXISTS one_first_order_reward_per_customer ON rewards(customer_id)
            WHERE source IN ('welcome', 'wheel');
        CREATE UNIQUE INDEX IF NOT EXISTS one_first_order_reward_per_phone ON rewards(phone_key)
            WHERE source IN ('welcome', 'wheel') AND status IN ('reserved', 'used');
    """)
    columns = db.columns("orders")
    for column, definition in (
        ("customer_id", "INTEGER REFERENCES customers(id) ON DELETE SET NULL"),
        ("reward_id", "INTEGER REFERENCES rewards(id) ON DELETE SET NULL"),
        ("discount_amount", "INTEGER NOT NULL DEFAULT 0 CHECK (discount_amount >= 0)"),
        ("discount_label", "TEXT NOT NULL DEFAULT ''"),
    ):
        if column not in columns:
            db.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")
    db.execute("CREATE INDEX IF NOT EXISTS orders_by_customer ON orders(customer_id)")
