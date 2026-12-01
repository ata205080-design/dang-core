from __future__ import annotations

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.privacy.adapters import build_supabase_deletion_adapters
from dang.privacy.finalizer import SupabaseAccountDeletionFinalizer
from dang.privacy.manifest import USER_DELETION_REQUIRED_RESOURCES
from dang.privacy.queue import SupabaseAccountDeletionQueue
from dang.privacy.worker import AccountDeletionExecutor


def build_account_deletion_executor(
    client: SupabaseRestClient,
    *,
    execution_enabled: bool = False,
    step_timeout_seconds: float = 240.0,
) -> AccountDeletionExecutor:
    """Compose the complete manifest-pinned executor; disabled by default."""
    queue = SupabaseAccountDeletionQueue(client)
    return AccountDeletionExecutor(
        queue=queue,
        adapters=build_supabase_deletion_adapters(client),
        required_resources=USER_DELETION_REQUIRED_RESOURCES,
        finalizer=SupabaseAccountDeletionFinalizer(queue=queue, auth_admin=client),
        execution_enabled=execution_enabled,
        step_timeout_seconds=step_timeout_seconds,
    )
