"""The browser-side rules run in Node against the same golden cases (review/tools/js-check.mjs)."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
CHECK = Path(__file__).parents[1] / "tools" / "js-check.mjs"


@pytest.mark.skipif(NODE is None, reason="Node 22+ runs the JS rule checks")
def test_js_rules_pass_their_golden_and_unit_checks():
    r = subprocess.run([NODE, str(CHECK)], capture_output=True, text=True, timeout=120, check=False)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-4000:]
