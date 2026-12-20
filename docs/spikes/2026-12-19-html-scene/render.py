"""SPIKE: render scene.html to a 1080x1920@30 MP4 frame by frame and time it.

Usage (from the bscode-studio venv): python render.py [seconds] [--png]
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
FPS = 30
args = [a for a in sys.argv[1:] if not a.startswith("--")]
DUR = float(args[0]) if args else 10.0
FMT = "png" if "--png" in sys.argv else "jpeg"
os.environ.setdefault(
    "PLAYWRIGHT_BROWSERS_PATH", str(HERE / "ms-playwright")
)
out = HERE / "muestra.mp4"
ff = subprocess.Popen(
    ["ffmpeg", "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS),
     "-c:v", "png" if FMT == "png" else "mjpeg", "-i", "-",
     "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
     "-movflags", "+faststart", str(out)],
    stdin=subprocess.PIPE,
)
shot = {"format": FMT, "optimizeForSpeed": True}
if FMT == "jpeg":
    shot["quality"] = 93
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 540, "height": 960}, device_scale_factor=2)
    page.goto((HERE / "scene.html").as_uri())
    page.wait_for_load_state("networkidle")
    page.evaluate("document.fonts.ready.then(() => true)")
    cdp = page.context.new_cdp_session(page)
    n = round(DUR * FPS)
    t0 = time.perf_counter()
    for i in range(n):
        page.evaluate("t => window.__seek(t)", i / FPS)
        ff.stdin.write(base64.b64decode(cdp.send("Page.captureScreenshot", shot)["data"]))
    elapsed = time.perf_counter() - t0
    browser.close()
ff.stdin.close()
ff.wait()
print(f"{n} frames ({FMT}) in {elapsed:.1f}s -> {n / elapsed:.1f} fps; "
      f"{elapsed / DUR:.2f}s per video second; 45s short ~ {45 * elapsed / DUR / 60:.1f} min")
