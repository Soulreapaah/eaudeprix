import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
@pytest.mark.parametrize("f", ["static/app.js", "static/chart.js", "functions/api/clicks/[[path]].js", "functions/api/alerts/[[path]].js"])
def test_scripts_parse(f):
    src = ROOT / f
    if f.startswith("functions/"):  # an ES module: check it as one
        r = subprocess.run(["node", "--input-type=module", "--check"], input=src.read_text(), capture_output=True, text=True)
    else:
        r = subprocess.run(["node", "--check", str(src)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
