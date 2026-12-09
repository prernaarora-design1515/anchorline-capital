-- Read-only role for the Vercel dashboard. Run once as the database OWNER role
-- (the role that runs migrations), on the DIRECT host, AFTER `anchorline migrate`.
-- Replace the placeholders before running. Do not commit a real password.
-- Neon: SQL passwords must be plaintext here, at least 12 characters.

CREATE ROLE anchorline_ro WITH LOGIN PASSWORD '<choose-a-strong-password>';
GRANT CONNECT ON DATABASE <your_database> TO anchorline_ro;
GRANT USAGE ON SCHEMA public TO anchorline_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO anchorline_ro;
-- Tables created later by the owner role (future migrations) are readable too.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO anchorline_ro;
-- Belt and braces: every transaction this role opens is read-only.
ALTER ROLE anchorline_ro SET default_transaction_read_only = on;
