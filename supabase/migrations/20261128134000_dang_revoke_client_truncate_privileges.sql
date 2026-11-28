-- TRUNCATE bypasses row-level security; API client roles must never hold this privilege.
revoke truncate on all tables in schema public from public, anon, authenticated;

-- Prevent future public tables created by this migration owner from inheriting client TRUNCATE.
alter default privileges in schema public
    revoke truncate on tables from public, anon, authenticated;
