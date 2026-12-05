begin;

-- Store only a versioned, product-independent fingerprint. Legacy rows remain
-- NULL: the original raw Play token is intentionally unavailable for backfill.
alter table public.organization_subscriptions
    add column provider_token_fingerprint text;

alter table public.organization_subscriptions
    add constraint organization_subscriptions_provider_token_fingerprint_format_check
    check (
        provider_token_fingerprint is null
        or (
            provider = 'google_play'
            and provider_token_fingerprint ~ '^play-token:v1:[0-9a-f]{64}$'
        )
    );

create unique index organization_subscriptions_google_play_token_fingerprint_uidx
    on public.organization_subscriptions (provider, provider_token_fingerprint)
    where provider = 'google_play'
      and provider_token_fingerprint is not null;

-- A replacement token can locate at most one predecessor. Return only the
-- minimum linkage/state fields needed by the trusted API; never expose tokens.
create or replace function public.resolve_google_play_token_predecessor(
    p_provider_token_fingerprint text
)
returns table (
    organization_id uuid,
    subscription_id uuid,
    plan_id uuid,
    product_id text,
    subscription_status text,
    current_period_end timestamptz
)
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required for Google Play token predecessor lookup'
            using errcode = '42501';
    end if;

    if p_provider_token_fingerprint is null
       or p_provider_token_fingerprint !~ '^play-token:v1:[0-9a-f]{64}$' then
        raise exception 'Invalid Google Play token fingerprint'
            using errcode = '22023';
    end if;

    return query
    select s.organization_id,
           s.id,
           s.plan_id,
           p.google_play_product_id,
           s.status,
           s.current_period_end
      from public.organization_subscriptions s
      join public.billing_plans p on p.id = s.plan_id
     where s.provider = 'google_play'
       and s.provider_token_fingerprint = p_provider_token_fingerprint;
end;
$function$;

revoke all on function public.resolve_google_play_token_predecessor(text)
    from public, anon, authenticated, service_role;
grant execute on function public.resolve_google_play_token_predecessor(text)
    to service_role;

commit;
