"""numpy reserves about 30 MB per CPU thread for matrix products the studio never does."""

from __future__ import annotations

import os
import subprocess
import sys


def _threads(env: dict[str, str]) -> str:
    code = "import bscode_studio.learning.model, os; print(os.environ['OPENBLAS_NUM_THREADS'])"
    base = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env=base | env
    )
    return out.stdout.strip()


def test_numpy_starts_with_one_thread_unless_told_otherwise():
    assert _threads({}) == "1"
    assert _threads({"OPENBLAS_NUM_THREADS": "4"}) == "4"
