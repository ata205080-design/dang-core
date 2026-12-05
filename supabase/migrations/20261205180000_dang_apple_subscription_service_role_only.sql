begin;

-- Apple subscription activation is a trusted-server operation. The API must
-- authenticate the organization owner/admin and verify the signed StoreKit
-- transaction before invoking this SECURITY DEFINER RPC with service_role.
-- Direct authenticated RPC calls must never be able to mint entitlements.
revoke all on function public.apply_apple_subscription(
    uuid, text, text, text, text, timestamptz, timestamptz, boolean, text
) from public, anon, authenticated;

grant execute on function public.apply_apple_subscription(
    uuid, text, text, text, text, timestamptz, timestamptz, boolean, text
) to service_role;

commit;
