begin;

-- Verify the RPC contract used by the API includes cancellation state in both
-- the argument list and returned row. Full behavior is covered by the existing
-- Google Play lifecycle SQL test after this migration is applied.
do $test$
declare
    v_signature regprocedure;
    v_definition text;
begin
    v_signature := to_regprocedure(
        'public.apply_google_play_subscription(uuid,text,text,text,text,timestamp with time zone,boolean,text)'
    );
    if v_signature is null then
        raise exception 'Google Play subscription RPC with cancellation argument is missing';
    end if;

    select pg_get_function_result(v_signature) into v_definition;
    if position('cancel_at_period_end boolean' in v_definition) = 0 then
        raise exception 'Google Play subscription RPC does not return cancellation state';
    end if;
end;
$test$;

rollback;
