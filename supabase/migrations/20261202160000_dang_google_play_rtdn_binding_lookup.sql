begin;

-- RTDN has no end-user bearer token. Resolve only the organization binding
-- for a verified Google Play product/subscription pair through a narrow,
-- service-role-only RPC rather than an unscoped PostgREST table read.
create or replace function public.resolve_google_play_subscription_binding(
    p_product_id text,
    p_provider_subscription_id text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_organization_id uuid;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required for Google Play binding lookup'
            using errcode = '42501';
    end if;

    if p_product_id is null or length(p_product_id) not between 1 and 200
       or p_provider_subscription_id is null
       or length(p_provider_subscription_id) not between 1 and 200 then
        raise exception 'Invalid Google Play subscription binding lookup'
            using errcode = '22023';
    end if;

    select s.organization_id
      into v_organization_id
      from public.organization_subscriptions s
      join public.billing_plans p on p.id = s.plan_id
     where s.provider = 'google_play'
       and s.provider_subscription_id = p_provider_subscription_id
       and p.google_play_product_id = p_product_id;

    return v_organization_id;
end;
$function$;

revoke all on function public.resolve_google_play_subscription_binding(text, text)
    from public, anon, authenticated;
grant execute on function public.resolve_google_play_subscription_binding(text, text)
    to service_role;

commit;
