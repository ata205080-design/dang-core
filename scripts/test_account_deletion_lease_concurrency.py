"""Race-test account-deletion lease fencing against disposable PostgreSQL.

The test holds a profile row lock so a worker pauses inside the fenced mutation
after acquiring the deletion-request row lock. Once its lease expires, a second
worker must skip that locked request; takeover is allowed only after the first
mutation commits.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import uuid

PSQL = ["psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1"]
USER_ID = str(uuid.uuid4())
REQUEST_ID = str(uuid.uuid4())
LEASE_TOKEN = str(uuid.uuid4())
BLOCKER_APP = f"deletion-race-blocker-{uuid.uuid4().hex}"
WORKER_APP = f"deletion-race-worker-{uuid.uuid4().hex}"
CHILDREN: list[subprocess.Popen[str]] = []


def env_for(app_name: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    if app_name:
        env["PGAPPNAME"] = app_name
    return env


def run_sql(statement: str, *, app_name: str | None = None) -> str:
    result = subprocess.run(
        PSQL,
        input=statement,
        check=False,
        capture_output=True,
        text=True,
        env=env_for(app_name),
        timeout=30,
    )
    if result.returncode:
        raise RuntimeError(f"psql failed: {result.stderr.strip()}\nSQL: {statement}")
    return result.stdout.strip()


def launch(statement: str, app_name: str) -> subprocess.Popen[str]:
    process = subprocess.Popen(
        PSQL,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env_for(app_name),
    )
    CHILDREN.append(process)
    assert process.stdin is not None
    process.stdin.write(statement)
    process.stdin.close()
    return process


def collect(process: subprocess.Popen[str], label: str) -> str:
    try:
        stdout, stderr = process.communicate(timeout=25)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        raise RuntimeError(f"{label} timed out: {stderr.strip()}")
    if process.returncode:
        raise RuntimeError(f"{label} failed: {stderr.strip()}")
    return stdout.strip()


def cleanup() -> None:
    for process in CHILDREN:
        if process.poll() is None:
            process.kill()
            process.communicate()
    run_sql(
        f"""
        delete from public.account_deletion_requests where id = '{REQUEST_ID}'::uuid;
        delete from auth.users where id = '{USER_ID}'::uuid;
        """
    )


def main() -> None:
    if os.getenv("PGDATABASE") != "dang_test" or not os.getenv("PGHOST"):
        raise RuntimeError("Refusing to run: this race test is restricted to disposable PGDATABASE=dang_test")

    try:
        run_sql(
            f"""
            insert into auth.users(id) values ('{USER_ID}'::uuid);
            insert into public.profiles(id, display_name)
            values ('{USER_ID}'::uuid, 'Deletion lease race fixture');
            insert into public.account_deletion_requests(
                id, user_id, status, attempt_count, lease_token, lease_expires_at, next_attempt_at
            ) values (
                '{REQUEST_ID}'::uuid, '{USER_ID}'::uuid, 'processing', 1,
                '{LEASE_TOKEN}'::uuid, clock_timestamp() + interval '2 seconds', now()
            );
            """
        )

        # Hold the profile row so the worker pauses after locking its request row.
        blocker = launch(
            f"""
            begin;
            select id from public.profiles where id = '{USER_ID}'::uuid for update;
            select pg_sleep(12);
            commit;
            """,
            BLOCKER_APP,
        )
        time.sleep(0.25)

        worker = launch(
            f"""
            begin;
            set local role service_role;
            select set_config('request.jwt.claim.role', 'service_role', true);
            select public.mutate_account_deletion_resource_fenced(
                '{REQUEST_ID}'::uuid, '{LEASE_TOKEN}'::uuid, '{USER_ID}'::uuid,
                'profile', 1, 'delete'
            );
            commit;
            """,
            WORKER_APP,
        )

        deadline = time.monotonic() + 8
        worker_waiting = False
        while time.monotonic() < deadline:
            worker_waiting = run_sql(
                f"""
                select exists (
                    select 1 from pg_stat_activity
                     where application_name = '{WORKER_APP}'
                       and wait_event_type = 'Lock'
                );
                """
            ) == "t"
            if worker_waiting:
                break
            if worker.poll() is not None:
                raise RuntimeError("Worker finished before entering the expected row-lock wait")
            time.sleep(0.1)
        if not worker_waiting:
            raise AssertionError("Worker never blocked on the profile row after acquiring the deletion lease")

        # The lease expires while the first worker still owns the request-row lock.
        time.sleep(1.2)
        competing_claim = run_sql(
            """
            set role service_role;
            select set_config('request.jwt.claim.role', 'service_role', true);
            select coalesce(json_agg(to_jsonb(c)), '[]'::json)::text
              from public.claim_account_deletion_request() c;
            """
        )
        if json.loads(competing_claim) != []:
            raise AssertionError(f"Second worker reclaimed a request during an in-flight mutation: {competing_claim}")

        collect(blocker, "profile-row blocker")
        affected = collect(worker, "fenced deletion worker")
        if affected.splitlines()[-1] != "1":
            raise AssertionError(f"Expected the fenced profile mutation to affect one row, got: {affected}")

        # Once the mutation commits, the expired lease may be reclaimed with a new token.
        reclaimed = json.loads(
            run_sql(
                """
                set role service_role;
                select set_config('request.jwt.claim.role', 'service_role', true);
                select coalesce(json_agg(to_jsonb(c)), '[]'::json)::text
                  from public.claim_account_deletion_request() c;
                """
            )
        )
        if len(reclaimed) != 1:
            raise AssertionError(f"Expired request was not reclaimable after mutation commit: {reclaimed}")
        item = reclaimed[0]
        if item.get("request_id") != REQUEST_ID or item.get("lease_token") == LEASE_TOKEN:
            raise AssertionError(f"Post-commit lease takeover did not issue a new fencing token: {item}")

        print(
            "PASS: competing worker could not reclaim an expired lease while the fenced mutation "
            "held the request lock; takeover succeeded with a new token after commit."
        )
    finally:
        cleanup()


if __name__ == "__main__":
    main()
