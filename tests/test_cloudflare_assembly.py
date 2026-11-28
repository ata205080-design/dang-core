from pathlib import Path

import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ASSEMBLER = ROOT / "scripts" / "assemble_cloudflare_test_worker.py"


def test_cloudflare_test_worker_assembles_captured_dependencies_and_pr_overlay(tmp_path):
    output = tmp_path / "dang-gateway-test"
    result = subprocess.run(
        [sys.executable, str(ASSEMBLER), "--output", str(output)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (output / "src" / "cf.js").is_file()
    assert (output / "worker.js").is_file()
    assert (output / "wrangler.toml").is_file()
    assert (output / ".dev.vars.example").is_file()
    assert not (output / ".dev.vars").exists()

    worker = (output / "worker.js").read_text(encoding="utf-8")
    config = (output / "wrangler.toml").read_text(encoding="utf-8")
    assert 'if(url.pathname==="/v1/gateway/verify")' in worker
    assert "export class GatewayReplayGuard extends DurableObject" in worker
    assert '[[durable_objects.bindings]]' in config
    assert 'name = "DANG_REPLAY"' in config
    assert 'class_name = "GatewayReplayGuard"' in config
    assert "[exports.GatewayReplayGuard]" in config
    assert 'type = "durable-object"' in config
    assert 'storage = "sqlite"' in config
    assert "No Cloudflare deployment" in result.stdout
