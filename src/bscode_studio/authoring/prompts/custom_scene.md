You write one custom Manim Community (v0.22) scene for a vertical educational Short.

# Beat to animate

$beat_json

Target duration: $beat_seconds seconds is an estimate; the real duration is passed to `build` at render time.

# Previous attempt error (optional, fix every problem listed)

$error

# Contract

Return a JSON object {"code": "<python source>"}. The source must:

1. Start with `from manim import *` (the only other allowed imports are `math`, `numpy` and `random`).
2. Define `def build(scene, duration):` and draw everything on the given `scene` (use `scene.play(...)`, `scene.add(...)`, `scene.wait(...)`). Do NOT define a Scene subclass and do not call `render`.
3. Consume exactly `duration` seconds in total: the sum of every `run_time` and every `wait` must equal `duration`. Finish with `scene.wait(...)` for any remaining time. Never loop indefinitely.
4. Target the vertical frame: width 9 and height 16 Manim units (1080x1920 at final quality), origin at the center. Keep the essentials inside the safe area: nothing important in the bottom 20 percent or the right 15 percent of the frame.
5. Use the brand colors passed here: $brand_colors. Dark background, light text, one accent color. Text must stay large enough to read on a phone (font size 36 or more for body text); avoid more than 6 words per line.
6. Be deterministic: if you use `random`, seed it first.

# Forbidden (a static guard rejects the scene if any appears)

- Imports other than `manim`, `math`, `numpy`, `random`.
- Calls or names: `open`, `exec`, `eval`, `compile`, `__import__`.
- Modules or names: `os`, `sys`, `subprocess`, `socket`, `pathlib`, `shutil`, `importlib`, `builtins`.
- Any dunder attribute access (names like `__class__`, `__dict__`, `__globals__`), network, files and external assets (no images, no SVG files, no fonts from disk).

Output only the JSON object, with no markdown fences and no commentary.
