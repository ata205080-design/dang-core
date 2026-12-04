from __future__ import annotations

import hashlib
import os
import subprocess
from uuid import uuid4


def psql(sql: str, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-A", "-t", "-q", "-c", sql],
        check=check,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
    )


def main() -> None:
    suffix = uuid4().hex
    organization_id = str(uuid4())
    legacy_owner_id = str(uuid4())
    owner_uid = f"phase243-concurrency-owner-{suffix}"
    accepted_uids = [
        f"phase243-concurrency-acceptor-a-{suffix}",
        f"phase243-concurrency-acceptor-b-{suffix}",
    ]
    token_hash = hashlib.sha256(uuid4().bytes).hexdigest()
    slug = f"phase-243-concurrency-{suffix}"

    setup_sql = f"""
        begin;
        select set_config('request.jwt.claim.role', 'service_role', true);
        insert into auth.users(id) values ('{legacy_owner_id}');
        insert into public.organizations(id, name, slug, status, created_by)
        values ('{organization_id}', 'Phase 243 Concurrency', '{slug}', 'active', '{legacy_owner_id}');
        insert into public.firebase_users(firebase_uid) values ('{owner_uid}');
        insert into public.organization_members(
            organization_id, user_id, firebase_uid, role, status
        ) values (
            '{organization_id}', null, '{owner_uid}', 'owner', 'active'
        );
        select public.create_firebase_org_invite(
            '{owner_uid}', '{organization_id}', '{token_hash}', 'operator',
            now() + interval '1 day'
        );
        commit;
    """
    psql(setup_sql)

    processes: list[subprocess.Popen[str]] = []
    for firebase_uid in accepted_uids:
        accept_sql = f"""
            begin;
            select set_config('request.jwt.claim.role', 'service_role', true);
            select public.accept_firebase_org_invite('{token_hash}', '{firebase_uid}');
            commit;
        """
        processes.append(
            subprocess.Popen(
                ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-A", "-t", "-q", "-c", accept_sql],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=os.environ.copy(),
            )
        )

    results = [process.communicate() + (process.returncode,) for process in processes]
    successes = [index for index, (_, _, code) in enumerate(results) if code == 0]
    if len(successes) != 1:
        raise RuntimeError(
            "Concurrent invite redemption must have exactly one winner; "
            f"return codes were {[code for _, _, code in results]}"
        )

    winner_uid = accepted_uids[successes[0]]
    count_sql = (
        "select count(*) from public.organization_members "
        f"where organization_id = '{organization_id}' "
        f"and firebase_uid in ('{accepted_uids[0]}', '{accepted_uids[1]}') "
        "and status = 'active';"
    )
    count = psql(count_sql).stdout.strip()
    accepted_sql = (
        "select accepted_by_firebase_uid from public.firebase_membership_invites "
        f"where token_hash = '{token_hash}';"
    )
    accepted_by = psql(accepted_sql).stdout.strip()
    if count != "1" or accepted_by != winner_uid:
        raise RuntimeError(
            "Concurrent invite redemption left an inconsistent result: "
            f"active_members={count}, accepted_by={accepted_by!r}, winner={winner_uid!r}"
        )

    cleanup_sql = f"""
        begin;
        delete from public.organizations where id = '{organization_id}';
        delete from public.firebase_users
         where firebase_uid in ('{owner_uid}', '{accepted_uids[0]}', '{accepted_uids[1]}');
        delete from auth.users where id = '{legacy_owner_id}';
        commit;
    """
    psql(cleanup_sql)
    print("Concurrent Firebase invite redemption passed: exactly one Firebase UID won.")


if __name__ == "__main__":
    main()
