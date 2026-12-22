# ADR 0005: HTML scene engine (Chromium frame capture) replaces Manim

Status: accepted (2026-12-20). Supersedes [ADR 0004](0004-manim-only-mvp.md).

## Context
The channel's motion style (spec `docs/superpowers/specs/2026-12-19-motion-style-design.md`) is web-native: glass cards, glows, a camera drift, typed code with syntax colors, count-ups, a 3D floor and big display type (Inter Bold). Manim draws these poorly and slowly, and its scenes are Python code, which made LLM-written `custom` scenes an AST-guard problem. The lyrics line was a third renderer (Pillow) with its own palette.

## Decision
Render every video (Shorts, lyrics, covers) as one HTML document per video in headless Chromium (Playwright) and capture it frame by frame into ffmpeg.

- **Timeline.** Every animation is a CSS animation with an absolute delay (seconds from video start) and `fill-mode: both`. `window.__seek(t)` pauses all animations at `t` (and positions path dots and count-ups), so a frame is a pure function of `t`. Beat timing comes from `schedule()` (word anchors when a voice alignment exists).
- **Capture.** 540x960 CSS px scaled by `device_scale_factor`, determinism flags (`--run-all-compositor-stages-before-draw`, no GPU, single raster thread), double `requestAnimationFrame` after each seek, CDP JPEG q93 piped to ffmpeg (libx264 crf 18). Output goes to `*.part.mp4` and is renamed on success.
- **Isolation.** Shorts and lyrics videos render in subprocess workers (`run_worker` in `render/engine.py`) with a scrubbed environment and a hard timeout that kills the process tree. Chromium may only read the staged scene folder: network, `data:` and any other local file are blocked and logged. The custom-scene probe and the cover run Chromium in the calling process (single pages; the probe gets sanitized fragments only), bounded by Playwright timeouts rather than a process kill. The lyrics video ran there too until 2026-12-21.
- **Kinds.** A registry of `KindSpec(template, plan)` per beat kind; templates are autoescaped Jinja and styles use brand CSS variables only. Custom fragments are asked to use the brand variables too, but colors are not enforced by the sanitizer.
- **Custom scenes.** The author writes an HTML/SVG fragment. A strict allowlist sanitizer raises on anything else (no scripts, URLs, event handlers, unknown properties or CSS functions outside a drawing-only allowlist), delays are shifted onto the video clock (commas inside `cubic-bezier()`/`steps()` kept), and a Chromium probe rejects fragments outside the content zone or with clipped text. Two refusals fall back to a `keyword` beat and record a `custom_fallback` event shown in the panel. Cached code that later rules refuse also renders as the `keyword` card, and the panel counts it in the same notice.

## Alternatives
- **Keep Manim and restyle it.** Cheapest change, but glass, blur, glow and web typography are either missing or very slow, and the look would still differ from the cover and panel.
- **Hyperframes / Remotion.** Need a Node toolchain and a second rendering model; Remotion's license needs checking for a monetized channel. Playwright + ffmpeg covers the need with what the project already uses for covers.
- **Real-time screen recording.** Not frame-exact; dropped frames under load break voice sync.

## Consequences
- One visual language and one engine for Shorts, lyrics and covers; brand colors are enforced by tests that scan documents for hex colors.
- Deterministic output, checked by rendering twice and comparing per-frame MD5 (also under CPU load).
- Measured: a 45 s Short at 1080x1920 renders in 2.5 to 3.1 min on the development machine (target 3 min, hard limit 5 min; see `docs/spikes/2026-12-19-html-scene/README.md`).
- Chromium is a runtime dependency (`playwright install chromium`); `doctor` checks it and the bundled fonts.
- Manim, its system dependencies and the Python AST guard for custom scenes are removed.
