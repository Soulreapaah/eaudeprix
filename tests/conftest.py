"""Every test runs on an empty data folder of its own (EAUDEPRIX_DATA), set before the package is imported."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="edp-test-"))
os.environ["EAUDEPRIX_DATA"] = str(TMP)
os.environ.pop("BOL_CLIENT_ID", None)
os.environ.pop("BOL_CLIENT_SECRET", None)
os.environ.pop("BOL_SITE_ID", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def clean_data():
    for x in TMP.iterdir():
        shutil.rmtree(x) if x.is_dir() else x.unlink()
    yield TMP
