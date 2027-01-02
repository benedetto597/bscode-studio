"""The helpers of the tests never touch the data of the running panel."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = """
import tests.conftest
from bscode_studio.config import Settings, _default_data_dir
mine = Settings(_env_file=None)
real = _default_data_dir()
assert real not in (mine.data_dir, *mine.data_dir.parents), mine.data_dir
assert real not in mine.secrets_dir.parents, mine.secrets_dir
"""


def test_a_script_with_the_helpers_stays_away_from_the_real_data():
    env = {k: v for k, v in os.environ.items() if not k.startswith("BSCODE_")}
    env["PYTHONPATH"] = os.pathsep.join((str(ROOT), str(ROOT / "src")))
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
