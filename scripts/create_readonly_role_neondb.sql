-- Ready-to-run version of create_readonly_role.sql for this project's Neon database (neondb).
-- Paste into the Neon console SQL Editor (database: neondb, role: neondb_owner).
-- Replace ONLY the password placeholder with a password you choose (12+ characters). Never commit it.

CREATE ROLE anchorline_ro WITH LOGIN PASSWORD '<choose-a-strong-password>';
GRANT CONNECT ON DATABASE neondb TO anchorline_ro;
GRANT USAGE ON SCHEMA public TO anchorline_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO anchorline_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO anchorline_ro;
ALTER ROLE anchorline_ro SET default_transaction_read_only = on;

-- Then the dashboard's connection string is the POOLED one for this role:
--   user anchorline_ro, host ending in "-pooler.<region>.aws.neon.tech", database neondb, sslmode=require
-- (Neon console -> Connect -> role anchorline_ro, "Connection pooling" ON, copy the string.)
-- Put it in Vercel -> anchorline-capital -> Settings -> Environment Variables as
--   DATABASE_URL_READONLY  (Production), then Deployments -> Redeploy.
