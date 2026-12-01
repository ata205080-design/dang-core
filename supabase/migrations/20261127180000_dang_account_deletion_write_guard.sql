begin;

drop policy if exists account_deletion_requests_insert_own
    on public.account_deletion_requests;

revoke insert, update, delete on public.account_deletion_requests from authenticated;

-- Requests are created only through the authenticated SECURITY DEFINER RPC.
-- Authenticated users retain read access to their own request via RLS.
commit;
