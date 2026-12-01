"""Full pipeline on a real device: telemetry in, a passing (possibly repaired) test out.

Opt in with C4_LIVE_E2E=1 and C4_E2E_CONFIG=<target app config>. It needs a booted
Android device with Settings, Appium on 4723 and Ollama with qwen3:8b.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "src" / "c4" / "ui" / "samples" / "sentry.json"


@pytest.mark.skipif(os.environ.get("C4_LIVE_E2E") != "1", reason="set C4_LIVE_E2E=1 to run")
def test_sentry_telemetry_becomes_a_passing_test_on_a_device(tmp_path) -> None:
    config = os.environ.get("C4_E2E_CONFIG")
    assert config, "set C4_E2E_CONFIG to a target app config"
    command = [
        sys.executable, "-m", "c4", "run", "--telemetry", str(SAMPLE), "--source", "sentry",
        "--config", config, "--runs-dir", str(tmp_path / "runs"), "--heal",
        "--embedder", os.environ.get("C4_E2E_EMBEDDER", "lexical"),
        "--repo-dir", str(tmp_path / "repo"), "--no-c3",
    ]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=900)
    assert completed.returncode == 0, completed.stderr[-2000:]

    records = json.loads((tmp_path / "runs" / "pipeline_report.json").read_text(encoding="utf-8"))
    assert len(records) == 1
    record = records[0]
    assert record["synthesis"]["status"] == "generated" and record["synthesis"]["steps"]
    assert record["status"] in {"executed", "healed"}, record["status"]
    if record["status"] == "healed":
        assert record["healing"]["final_status"] == "passed_after_healing"
        assert (tmp_path / "repo").exists()
