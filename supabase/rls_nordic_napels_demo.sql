-- Row level security for the classroom demo schema.
--
-- The app connects as the role that owns these tables. Table owners are not
-- bound by row level security, so the app keeps working. Supabase's public
-- roles (anon and authenticated, used by the Data API and supabase-js) get no
-- privileges and no policies, so they can neither see nor change any row.
--
-- The app also turns RLS on by itself at startup for every table it owns, so
-- new tables are covered too. This script does the same once by hand and adds
-- the REVOKEs. It is safe to run more than once.
--
-- Run it in Supabase -> SQL Editor. Replace nordic_napels_demo with
-- nordic_napels to protect the private schema as well. If it stops with
-- "must be owner of table", the SQL Editor's role does not own the app's
-- tables: then rely on the app, which enables RLS itself at startup, and
-- run only the check at the bottom.

DO $$
DECLARE
    target_schema text := 'nordic_napels_demo';
    t record;
BEGIN
    FOR t IN
        SELECT c.relname
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = target_schema AND c.relkind = 'r'
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', target_schema, t.relname);
        EXECUTE format('REVOKE ALL ON TABLE %I.%I FROM anon, authenticated', target_schema, t.relname);
    END LOOP;
    EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA %I FROM anon, authenticated', target_schema);
    EXECUTE format('REVOKE USAGE ON SCHEMA %I FROM anon, authenticated', target_schema);
END
$$;

-- Check: every table should show rowsecurity = true.
SELECT tablename, rowsecurity
FROM pg_tables
WHERE schemaname = 'nordic_napels_demo'
ORDER BY tablename;
