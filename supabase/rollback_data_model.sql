-- Rollback for the supabase-platform data model, if the old code must run again.
--
-- Nothing old was deleted by the migration: menu_overrides is untouched and the
-- old booking column is kept as legacy_table_numbers. This script makes the old
-- code's tables look as it expects. Run it in Supabase -> SQL Editor right after
-- putting the old code back on master, then reboot the Streamlit app.
--
-- Menu edits and new dishes saved after the switch live only in menu_items and
-- are not copied back. The paid correction for picked-up orders is kept: it is
-- a data fix, not a schema change.

BEGIN;
SET LOCAL search_path TO nordic_napels_demo;

-- Bookings: give the old column back, including bookings made after the switch.
ALTER TABLE bookings RENAME COLUMN legacy_table_numbers TO table_numbers;
UPDATE bookings b SET table_numbers = COALESCE((
    SELECT string_agg(t.table_no::text, ',' ORDER BY t.table_no)
    FROM booking_tables t WHERE t.booking_id = b.id), '');
DROP VIEW IF EXISTS booking_details;

-- The old code writes an empty order number for gift card purchases.
ALTER TABLE gift_events DROP CONSTRAINT IF EXISTS gift_events_order_ref_fkey;
UPDATE gift_events SET order_ref = '' WHERE order_ref IS NULL;
ALTER TABLE gift_events ALTER COLUMN order_ref SET DEFAULT '';
ALTER TABLE gift_events ALTER COLUMN order_ref SET NOT NULL;

-- The old code inserts sessions as (token, csrf, expires).
ALTER TABLE sessions DROP COLUMN IF EXISTS email;
ALTER TABLE sessions DROP COLUMN IF EXISTS role;

-- If the new code comes back later, copy bookings and menu edits made in the
-- meantime again instead of trusting the tables from before the rollback.
DELETE FROM booking_tables;
DELETE FROM schema_migrations
WHERE name IN ('2026-12-booking-tables', '2026-12-menu-overrides', '2026-12-gift-order-ref-null');

COMMIT;
