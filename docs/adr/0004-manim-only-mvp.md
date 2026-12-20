# ADR 0004: Manim CE as the only render engine in the MVP

Status: superseded by [ADR 0005](0005-html-scene-engine.md) (2026-12-20); accepted 2026-11-24

## Context
The first content line (education) is diagram and code explanations, which are Manim-native. A second render toolchain adds setup and test surface.

## Decision
Render with Manim Community Edition only, in a subprocess worker with a scrubbed environment and exact frame counts; compose with ffmpeg and burn ASS captions. HTML-to-video is deferred to a later phase.

## Alternatives
- **Hyperframes or Playwright frame capture.** Needs a second toolchain (Hyperframes likely needs a newer Node than the development machine has; unverified) and is not needed for the MVP line.

## Consequences
- One toolchain, deterministic frame-exact output, simpler CI.
- Less suited to web-style layouts; those would need the deferred engine.
- Manim `Text` rendering is slow with many system fonts; fonts are scoped to the brand set (155 s down to 49 s in a measured case).
