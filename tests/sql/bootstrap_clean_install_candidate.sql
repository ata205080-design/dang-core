-- Disposable Supabase platform prerequisites for baseline replay only.
-- This fixture is not a production migration and creates no application data.

DO $roles$
BEGIN
    CREATE ROLE anon NOLOGIN;
EXCEPTION WHEN duplicate_object THEN NULL;
END
$roles$;

DO $roles$
BEGIN
    CREATE ROLE authenticated NOLOGIN;
EXCEPTION WHEN duplicate_object THEN NULL;
END
$roles$;

DO $roles$
BEGIN
    CREATE ROLE service_role NOLOGIN BYPASSRLS;
EXCEPTION WHEN duplicate_object THEN
    ALTER ROLE service_role BYPASSRLS;
END
$roles$;

DO $roles$
BEGIN
    CREATE ROLE supabase_admin NOLOGIN;
EXCEPTION WHEN duplicate_object THEN NULL;
END
$roles$;

CREATE SCHEMA IF NOT EXISTS auth;
CREATE TABLE IF NOT EXISTS auth.users (
    id uuid PRIMARY KEY
);

CREATE OR REPLACE FUNCTION auth.uid()
RETURNS uuid
LANGUAGE sql
STABLE
AS $function$
    SELECT NULLIF(current_setting('request.jwt.claim.sub', true), '')::uuid;
$function$;

CREATE OR REPLACE FUNCTION auth.role()
RETURNS text
LANGUAGE sql
STABLE
AS $function$
    SELECT NULLIF(current_setting('request.jwt.claim.role', true), '');
$function$;

REVOKE ALL ON FUNCTION auth.uid() FROM PUBLIC, anon, service_role;
REVOKE ALL ON FUNCTION auth.role() FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA auth TO authenticated, service_role;
GRANT EXECUTE ON FUNCTION auth.uid() TO authenticated;
GRANT EXECUTE ON FUNCTION auth.role() TO service_role;

ALTER TABLE auth.users OWNER TO postgres;
ALTER FUNCTION auth.uid() OWNER TO postgres;
ALTER SCHEMA auth OWNER TO postgres;
