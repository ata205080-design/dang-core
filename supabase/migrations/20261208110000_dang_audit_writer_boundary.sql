-- DANG audit writer boundary.
-- Authenticated clients retain the existing RLS-scoped read policy only.
-- Trusted server-side components may append; no role receives update/delete.
begin;

revoke all on table public.audit_events
    from public, anon, authenticated, service_role;

grant select on table public.audit_events to authenticated;
grant insert on table public.audit_events to service_role;

comment on table public.audit_events is
    'Append-only audit event store; reads are tenant-role scoped and writes are reserved for trusted server components';

commit;
