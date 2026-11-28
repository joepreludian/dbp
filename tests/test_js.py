import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def _node_major() -> int:
    if NODE is None:
        return 0
    out = subprocess.run([NODE, "--version"], capture_output=True, text=True).stdout
    return int(out.strip().lstrip("v").split(".")[0] or 0)


@pytest.mark.skipif(_node_major() < 20, reason="needs Node 20 or newer")
def test_js_suites_pass():
    suites = sorted(str(p) for p in (ROOT / "tests" / "js").glob("*.test.js"))
    assert suites
    proc = subprocess.run([NODE, "--test", *suites], cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, proc.stdout + proc.stderr
