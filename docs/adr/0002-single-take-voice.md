# ADR 0002: Single-take voice with automatic alignment

Status: accepted (2026-11-24)

## Context
Videos are faceless and narrated by the author's own voice, recorded from a phone. Animation timing must follow the voice, and the daily human budget is about one hour.

## Decision
Record one take of the whole script. The panel uploads it, ffmpeg cleans it (two-pass loudnorm to -14 LUFS, mono 48 kHz), faster-whisper (`small`, CPU, int8) produces word timestamps, fuzzy anchors align them to the script, and the beat durations drive a final re-render.

## Alternatives
- **B. One take per beat in a teleprompter UI.** Exact sync and per-sentence retakes, but more taps and choppier delivery.

## Consequences
- Natural intonation and a short recording step.
- A flub means re-recording or trimming; alignment can fail on ad-libs or low confidence, so failures surface as clear cards in the panel instead of silent drift.
- Transcription costs CPU time (about 16.6 s for 46 s of audio on the target laptop, see `docs/spikes/`).
