-- Enterprise AI Platform — PostgreSQL initialisation
-- Runs once on first container start against the enterprise_ai database

CREATE EXTENSION IF NOT EXISTS "pgcrypto";   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";  -- uuid_generate_v5() for deterministic PKs
CREATE EXTENSION IF NOT EXISTS "pg_trgm";    -- trigram similarity for text search

-- Define UUID namespace constants for deterministic IDs
CREATE OR REPLACE FUNCTION uuid_ns_dns() RETURNS uuid AS $$
  SELECT '6ba7b810-9dad-11d1-80b4-00c04fd430c8'::uuid;
$$ LANGUAGE sql IMMUTABLE;
