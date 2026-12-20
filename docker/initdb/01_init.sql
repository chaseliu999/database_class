-- ── Docker PG16 — extension bootstrap ────────────────────────────────────────
-- Runs automatically on first container start (docker-entrypoint-initdb.d/).
-- Creates the same 4 application roles used by the native PG18 schema,
-- then enables vector and age extensions.

-- Application roles (mirror native PG18 setup)
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'culinary_guest')
  THEN CREATE ROLE culinary_guest  NOLOGIN; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'culinary_member')
  THEN CREATE ROLE culinary_member NOLOGIN; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'culinary_creator')
  THEN CREATE ROLE culinary_creator NOLOGIN; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'culinary_admin')
  THEN CREATE ROLE culinary_admin  NOLOGIN; END IF;
END $$;

-- Extensions
CREATE EXTENSION IF NOT EXISTS vector;   -- pgvector (from pgvector/pgvector:pg16 base)
CREATE EXTENSION IF NOT EXISTS age;      -- Apache AGE graph engine

-- Make AGE catalog visible in default search_path
ALTER DATABASE culinary SET search_path = ag_catalog, public;

-- Confirm
SELECT extname, extversion FROM pg_extension
WHERE extname IN ('vector', 'age')
ORDER BY extname;
