#!/usr/bin/env python3
"""Exercise real concurrent operation-ledger RPC calls against disposable PostgreSQL.

Requires an already bootstrapped database with the operation-ledger migration applied.
The test creates isolated fixture rows and short-lived test triggers, then removes them.
Never point this script at the canonical/production database.
"""
from __future__ import annotations

import json
import os
import subprocess
import uuid


PSQL = ["psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1"]
ORG_ID = str(uuid.uuid4())
ACTOR_ID = str(uuid.uuid4())
IDEMPOTENCY_KEY = f"concurrency-accept-{uuid.uuid4().hex}"
OPERATION_ID: str | None = None


def sql(statement: str) -> str:
    result = subprocess.run(
        [*PSQL, "-c", statement],
        check=False,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        timeout=30,
    )
    if result.returncode:
        raise RuntimeError(
            f"psql failed ({result.returncode}): {result.stderr.strip()}\nSQL: {statement}"
        )
    return result.stdout.strip()


def launch(statement: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [*PSQL, "-c", statement],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )


def collect(process: subprocess.Popen[str]) -> str:
    try:
        stdout, stderr = process.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        raise RuntimeError(f"concurrent psql call timed out: {stderr.strip()}")
    if process.returncode:
        raise RuntimeError(
            f"concurrent psql failed ({process.returncode}): {stderr.strip()}"
        )
    return stdout.strip()


def acceptance_sql(request_id: str) -> str:
    return (
        "select public.accept_agent_operation("
        f"'{ORG_ID}'::uuid, '{ACTOR_ID}'::uuid, 'inventory.adjust', "
        f"'{IDEMPOTENCY_KEY}', 1::smallint, repeat('a', 64), '{request_id}', "
        """'{"warehouse_id":"CONCURRENCY-TEST","delta":1}'::jsonb, 5"""
        ")::text"
    )


def cleanup() -> None:
    sql(
        """
        drop trigger if exists test_pause_operation_acceptance on public.agent_operations;
        drop trigger if exists test_pause_operation_claim on public.agent_operations;
        drop trigger if exists test_pause_outbox_claim on public.agent_outbox;
        drop function if exists public.test_pause_operation_acceptance();
        drop function if exists public.test_pause_operation_claim();
        drop function if exists public.test_pause_outbox_claim();
        """
    )
    sql(
        f"delete from public.organizations where id = '{ORG_ID}'::uuid;"
    )
    sql(f"delete from auth.users where id = '{ACTOR_ID}'::uuid;")


def main() -> None:
    global OPERATION_ID

    # Refuse to run unless the CI/disposable database connection is explicit.
    if not os.getenv("PGHOST") or not os.getenv("PGDATABASE"):
        raise RuntimeError("PGHOST and PGDATABASE must identify a disposable PostgreSQL database")

    try:
        sql(
            f"""
            drop trigger if exists test_pause_operation_acceptance on public.agent_operations;
            drop trigger if exists test_pause_operation_claim on public.agent_operations;
            drop trigger if exists test_pause_outbox_claim on public.agent_outbox;
            insert into auth.users(id) values ('{ACTOR_ID}'::uuid);
        insert into public.organizations(id) values ('{ORG_ID}'::uuid);
        insert into public.organization_members(organization_id, user_id, role, status)
        values ('{ORG_ID}'::uuid, '{ACTOR_ID}'::uuid, 'operator', 'active');

        create or replace function public.test_pause_operation_acceptance()
        returns trigger language plpgsql as $test$
        begin
            if new.idempotency_key = '{IDEMPOTENCY_KEY}' then
                perform pg_sleep(1);
            end if;
            return new;
        end;
        $test$;
        create trigger test_pause_operation_acceptance
        before insert on public.agent_operations
        for each row execute function public.test_pause_operation_acceptance();

        create or replace function public.test_pause_operation_claim()
        returns trigger language plpgsql as $test$
        begin
            if new.status = 'running' and old.status <> 'running' then
                perform pg_sleep(1);
            end if;
            return new;
        end;
        $test$;
        create trigger test_pause_operation_claim
        before update on public.agent_operations
        for each row execute function public.test_pause_operation_claim();

        create or replace function public.test_pause_outbox_claim()
        returns trigger language plpgsql as $test$
        begin
            if new.status = 'processing' and old.status <> 'processing' then
                perform pg_sleep(1);
            end if;
            return new;
        end;
        $test$;
        create trigger test_pause_outbox_claim
        before update on public.agent_outbox
        for each row execute function public.test_pause_outbox_claim();
            """
        )
        # Force two transactions to overlap while the first insert holds the unique key.
        first = launch(acceptance_sql(f"request-a-{uuid.uuid4().hex}"))
        second = launch(acceptance_sql(f"request-b-{uuid.uuid4().hex}"))
        accepted = json.loads(collect(first))
        replayed = json.loads(collect(second))
        if {accepted.get("outcome"), replayed.get("outcome")} != {"accepted", "replayed"}:
            raise AssertionError(f"concurrent acceptance outcomes were unexpected: {accepted}, {replayed}")
        OPERATION_ID = accepted.get("operation_id")
        if not OPERATION_ID or replayed.get("operation_id") != OPERATION_ID:
            raise AssertionError(f"concurrent idempotent calls returned different IDs: {accepted}, {replayed}")

        counts = json.loads(
            sql(
                f"""
                select json_build_object(
                    'operations', (select count(*) from public.agent_operations
                        where organization_id = '{ORG_ID}'::uuid and idempotency_key = '{IDEMPOTENCY_KEY}'),
                    'outbox', (select count(*) from public.agent_outbox
                        where operation_id = '{OPERATION_ID}'::uuid
                          and event_type = 'agent.operation.accepted')
                )::text
                """
            )
        )
        if counts != {"operations": 1, "outbox": 1}:
            raise AssertionError(f"concurrent acceptance duplicated durable rows: {counts}")

        # The row-locking claim RPC must grant one worker and reject the other.
        claim_a = launch(
            f"select public.claim_agent_operation('{ORG_ID}'::uuid, '{OPERATION_ID}'::uuid, 'race-worker-a', 60)::text"
        )
        claim_b = launch(
            f"select public.claim_agent_operation('{ORG_ID}'::uuid, '{OPERATION_ID}'::uuid, 'race-worker-b', 60)::text"
        )
        claims = [json.loads(collect(claim_a)), json.loads(collect(claim_b))]
        outcomes = sorted(item.get("outcome", "") for item in claims)
        if outcomes != ["acquired", "not_claimable"]:
            raise AssertionError(f"concurrent operation claims were not exclusive: {claims}")

        lease_owner = next(item for item in claims if item.get("outcome") == "acquired")
        if not lease_owner.get("lease_token") or not lease_owner.get("lease_generation"):
            raise AssertionError(f"winning claim omitted its fencing data: {lease_owner}")

        # SKIP LOCKED must keep a second concurrent dispatcher from leasing the same event.
        outbox_a = launch(
            "select coalesce(jsonb_agg(jsonb_build_object('id', id, 'lease_token', lease_token)), "
            "'[]'::jsonb)::text from public.claim_agent_outbox('race-outbox-a', 1, 60)"
        )
        outbox_b = launch(
            "select coalesce(jsonb_agg(jsonb_build_object('id', id, 'lease_token', lease_token)), "
            "'[]'::jsonb)::text from public.claim_agent_outbox('race-outbox-b', 1, 60)"
        )
        deliveries = [json.loads(collect(outbox_a)), json.loads(collect(outbox_b))]
        if sorted(len(items) for items in deliveries) != [0, 1]:
            raise AssertionError(f"outbox event was leased more than once or not at all: {deliveries}")
        leases = [item[0] for item in deliveries if item]
        if not leases[0].get("lease_token"):
            raise AssertionError(f"outbox lease omitted its token: {leases}")

        persisted = json.loads(
            sql(
                f"""
                select json_build_object(
                    'operation_attempts', attempt_count,
                    'operation_generation', lease_generation,
                    'outbox_attempts', (select attempt_count from public.agent_outbox
                        where operation_id = '{OPERATION_ID}'::uuid)
                )::text
                from public.agent_operations where id = '{OPERATION_ID}'::uuid
                """
            )
        )
        if persisted != {"operation_attempts": 1, "operation_generation": 1, "outbox_attempts": 1}:
            raise AssertionError(f"unexpected durable claim counters: {persisted}")

        print(
            "PASS: concurrent idempotent acceptance created one operation/outbox; "
            "concurrent operation claim had one owner; concurrent outbox claim had one owner."
        )
    finally:
        cleanup()


if __name__ == "__main__":
    main()
