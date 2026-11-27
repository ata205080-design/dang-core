begin;

-- Google Play product IDs are configured per plan and are not app-wide constants.
alter table public.billing_plans
    add column if not exists google_play_product_id text;

create unique index if not exists billing_plans_google_play_product_id_uidx
    on public.billing_plans (google_play_product_id)
    where google_play_product_id is not null;

-- Pub/Sub is authenticated independently from end-user sessions. Only the
-- trusted API service role may apply an RTDN state after re-verÿÿÿ