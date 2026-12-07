-- DANG BASELINE RECONSTRUCTION
-- Version: 20261116100312_dang_initial_private_schema
-- Provenance: reconstructed from the canonical DANG live catalog on 2026-12-07.
-- This is a clean-install source reconstruction, not the original historical byte stream.
-- It is not to be re-applied to the already-migrated canonical project.

begin;

create schema if not exists private;

revoke all on schema private from public;
revoke all on schema private from anon;
revoke all on schema private from authenticated;

grant usage on schema private to authenticated, service_role;

comment on schema private is
    'DANG internal authorization and trigger helpers; not an exposed Data API schema';

commit;
