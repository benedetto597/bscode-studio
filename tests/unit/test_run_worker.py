"""``run_worker``: a render subprocess that hangs, dies or is interrupted never takes the
caller with it. Stand-in worker modules (no Chromium) run as real processes."""

from __future__ import annotations

import json
import logging
import subprocess
import time
from pathlib import Path

import pytest

from bscode_studio.render import engine

# A worker that starts its own child (as the real one starts Chromium) and never ends.
HUNG = """
import subprocess, sys, time
beat = '''
import time
for _ in range(600):
    open("beat.txt", "a").write(".")
    time.sleep(0.05)
'''
subprocess.Popen([sys.executable, "-c", beat])
print("child started", flush=True)
time.sleep(600)
"""


def _worker(folder: Path, source: str, name: str = "stand_in") -> str:
    """The worker's cwd is ``out``'s folder, so ``python -m`` finds a module written there."""
    (folder / f"{name}.py").write_text(source, encoding="utf-8")
    return name


def _wait_for(path: Path, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not path.is_file():
        assert time.monotonic() < deadline, f"{path.name} never appeared"
        time.sleep(0.05)


def _assert_stopped(beat: Path) -> None:
    size = beat.stat().st_size
    time.sleep(0.6)
    assert beat.stat().st_size == size, "the worker's child is still running"


def test_worker_gets_the_job_file_and_returns_the_video(tmp_path):
    module = _worker(
        tmp_path,
        "import json, sys\n"
        "job = json.load(open(sys.argv[1], encoding='utf-8'))\n"
        "open(job['out'], 'w').write(job['word'])\n",
    )
    out = tmp_path / "final.mp4"
    assert engine.run_worker(module, {"out": str(out), "word": "canción"}, out, timeout=30) == out
    assert out.is_file()
    job = json.loads((tmp_path / "job-final.json").read_text(encoding="utf-8"))
    assert job["word"] == "canción"


def test_timed_out_worker_is_killed_with_its_children(tmp_path):
    module = _worker(tmp_path, HUNG)
    out = tmp_path / "final.mp4"
    out.write_bytes(b"old-video")
    leftovers = [tmp_path / "final.part.mp4", tmp_path / "thumb.part.png"]
    for path in leftovers:
        path.write_bytes(b"half")
    started = time.monotonic()
    with pytest.raises(engine.RenderError, match="timeout after 5s") as err:
        engine.run_worker(module, {}, out, timeout=5, partials=[leftovers[1]])
    assert time.monotonic() - started < 15
    assert "child started" in err.value.log_tail
    _assert_stopped(tmp_path / "beat.txt")
    assert out.read_bytes() == b"old-video"
    assert not [p for p in leftovers if p.exists()]


def test_interrupted_caller_kills_the_worker(tmp_path, monkeypatch):
    module = _worker(tmp_path, HUNG)
    beat = tmp_path / "beat.txt"

    class CtrlC(subprocess.Popen):
        interrupted = False  # on the class: only the first wait is interrupted

        def communicate(self, *args, **kw):
            if not CtrlC.interrupted:
                CtrlC.interrupted = True
                _wait_for(beat)
                raise KeyboardInterrupt
            return super().communicate(*args, **kw)

    monkeypatch.setattr(engine.subprocess, "Popen", CtrlC)
    with pytest.raises(KeyboardInterrupt):
        engine.run_worker(module, {}, tmp_path / "final.mp4", timeout=60)
    _assert_stopped(beat)


def test_failed_worker_logs_its_last_output(tmp_path, caplog):
    module = _worker(tmp_path, "import sys\nprint('ffmpeg failed: no space left')\nsys.exit(3)\n")
    with caplog.at_level(logging.ERROR, logger=engine.__name__):
        with pytest.raises(engine.RenderError, match="exited with code 3") as err:
            engine.run_worker(module, {}, tmp_path / "final.mp4", timeout=30)
    assert "no space left" in err.value.log_tail
    assert "no space left" in caplog.text


def test_worker_without_a_new_video_is_an_error(tmp_path):
    out = tmp_path / "final.mp4"
    out.write_bytes(b"old-video")
    with pytest.raises(engine.RenderError, match="produced no video"):
        engine.run_worker(_worker(tmp_path, "pass\n"), {}, out, timeout=30)


def test_worker_never_sees_the_parent_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("BSCODE_FAKE_TOKEN", "do-not-leak")
    module = _worker(
        tmp_path,
        "import json, os, sys\n"
        "out = json.load(open(sys.argv[1], encoding='utf-8'))['out']\n"
        "open(out, 'w').write(os.environ.get('BSCODE_FAKE_TOKEN', 'clean'))\n",
    )
    out = tmp_path / "final.mp4"
    engine.run_worker(module, {"out": str(out)}, out, timeout=30)
    assert out.read_text() == "clean"
