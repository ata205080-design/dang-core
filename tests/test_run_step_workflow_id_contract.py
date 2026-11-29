from pathlib import Path
import re


def test_run_step_recovery_rpc_signature_matches_adapter_workflow_id_parameter():
    root = Path(__file__).resolve().parents[1]
    base_migration = (root / "supabase/migrations/20261126230000_dang_run_step_recovery.sql").read_text()
    migration = (root / "supabase/migrations/20261126233000_dang_run_step_workflow_reference.sql").read_text()
    adapter = (root / "apps/api/src/dang/tools/supabase_execution_persistence.py").read_text()
    function = re.search(
        r"create\s+(?:or\s+replace\s+)?function\s+public\.record_agent_run_step\s*\((.*?)\)\s*returns",
        migration, flags=re.IGNORECASE | re.DOTALL,
    )
    assert "add column workflow_id" not in base_migration.lower()
    assert function is not None
    signature = function.group(1).lower()
    assert "p_workflow_id text" in signature
    assert "length(p_workflow_id) not between 1 and 128" in migration
    assert "p_workflow_id" in adapter
    assert "workflow_id = coalesce(agent_run_steps.workflow_id, excluded.workflow_id)" in migration
    assert "'workflow_id', s.workflow_id" in migration
    assert "record_agent_run_step(uuid, uuid, integer, text, text, text, text, jsonb, jsonb, text, text, uuid, text)" in migration
