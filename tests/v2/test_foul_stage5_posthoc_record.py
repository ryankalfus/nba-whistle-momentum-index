"""The post hoc O script is a record: it never overwrites its output, and it refuses before any locked read."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "research/foul_predictors_2026_12_11/stage5/posthoc_O.py"
RECORD = SCRIPT.with_name("posthoc_O.json")


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT / "src"), env.get("PYTHONPATH")]))
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=300, check=False)


def test_default_output_is_the_committed_record_and_is_refused(tmp_path):
    before = RECORD.read_bytes()
    proc = _run("--data-root", str(tmp_path), cwd=tmp_path)
    assert proc.returncode != 0
    assert "refusing to overwrite" in proc.stderr
    assert RECORD.read_bytes() == before


def test_existing_output_is_refused(tmp_path):
    out = tmp_path / "existing.json"
    out.write_text("{}\n", encoding="utf-8")
    proc = _run("--data-root", str(tmp_path), "--output", str(out), cwd=tmp_path)
    assert proc.returncode != 0
    assert "refusing to overwrite" in proc.stderr
    assert out.read_text(encoding="utf-8") == "{}\n"
