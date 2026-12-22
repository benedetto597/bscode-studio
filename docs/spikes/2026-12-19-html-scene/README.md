# HTML scene engine: render timing

`render.py` and `scene.html` are the throwaway spike behind ADR 0005 (10 s at 1080x1920@30 in 21 s). The numbers below come from the real engine.

## 45 s final render (2026-12-21)

`authoring/fake_storyboard.json` (title card, concept flow, code reveal, array steps, end card) with its durations scaled to 45 s, `RenderPreset.final` (1080x1920@30, 1350 frames), i5-8250U, no GPU. Target: 3 min; hard limit: 5 min.

| Run | Wall time | Per video second |
|---|---|---|
| 1 | 185.8 s | 4.1 s |
| 2 | 151.5 s | 3.4 s |

- Within the 5 min limit. Around the 3 min target, not safely under it: run 1 missed it by 6 s while the laptop was also doing light work.
- Both runs gave the same video (same MD5 of the decoded frames).
- The real engine is slower per video second than the spike (2.1 s), which had one simple scene.

To repeat it, from the repo root with the project venv:

```python
import tempfile
from pathlib import Path
from time import perf_counter

from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.render.engine import RenderPreset, render_storyboard

raw = Path("src/bscode_studio/authoring/fake_storyboard.json").read_text("utf-8")
sb = load_storyboard(raw)
total = sum(b.est_seconds for b in sb.beats)
durations = [b.est_seconds * 45 / total for b in sb.beats]
out = Path(tempfile.gettempdir()) / "final45" / "final45.mp4"
start = perf_counter()
render_storyboard(sb, durations, out, RenderPreset.final, {}, Path("brand"))
print(f"{perf_counter() - start:.1f} s")
```
