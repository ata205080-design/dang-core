begin;
revoke all on function private.can_manage_org_billing(uuid)
    from public, anon, authenticated, service_role;
commit;
