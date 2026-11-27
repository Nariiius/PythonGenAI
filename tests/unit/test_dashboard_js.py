"""Run the dependency-free dashboard tests wherever Node.js is installed."""

import shutil
import subprocess
from pathlib import Path

import pytest

DASHBOARD_TEST = Path(__file__).parents[1] / "web" / "dashboard.test.cjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_dashboard_script_behavior():
    result = subprocess.run(
        ["node", "--test", str(DASHBOARD_TEST)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr
