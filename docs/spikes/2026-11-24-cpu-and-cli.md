# Spike: CPU and CLI facts (2026-11-24)

Machine: i5-8250U, 16 GB, no GPU, Windows 11. Python venv with manim 0.22.1, faster-whisper 1.2, av 19.0.2 (see finding 1).

## Values for later tasks

| Item | Value |
| --- | --- |
| `RenderPreset.final` | 1080x1920, 30 fps, `--resolution 1080,1920 --frame_rate 30`. No reduced quality needed. Measured 48.5 s (target <= 300 s). Do not rely on `-qh` alone: it implies 60 fps; pass resolution and fps explicitly. |
| `RenderPreset.preview` | 540x960, 15 fps: 26.8 s for the same 45 s scene. |
| Fallback (spec 13) | Not needed. Reference only: 720x1280 @ 30 fps took 35.4 s. |
| `WHISPER_MODEL` | `small` (`device="cpu"`, `compute_type="int8"`, `language="es"`, `word_timestamps=True`): 16.6 s for 46.3 s of audio (limit 3 min per 45 s). `base`: 5.4 s. Model load: small 2.9 s (cached), base 8.1 s. |
| claude argv | `["claude", "-p", PROMPT, "--output-format", "json", "--json-schema", json.dumps(schema), "--tools", "", "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"]` |
| Envelope key | `structured_output` (parsed object). `result` holds the same data as a JSON string. Check `is_error` and `subtype == "success"`. |
| Task Scheduler | Works. One-shot task, current user, `LogonType Interactive` (no stored password), exit 0, auth fine without a console. Task removed and confirmed gone. |

## Findings

1. **PyAV 19 breaks faster-whisper 1.2.** `transcribe()` on a file path raises `TypeError: open() got an unexpected keyword argument 'metadata_errors'` with av 19.0.2. Verified working with `av==16.1.0` (also 15.1.0 imports and accepts the kwarg; 14.4.0 had no installable wheel). Action for Task 1/pyproject follow-up: add `"av>=15,<17"` (16.1.0 is the verified version). Versions 17 and 18 were not tested.
2. **ffmpeg** installed with `winget install --id Gyan.FFmpeg -e` (ffmpeg 9.1 full build). The binary is at `%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe`. A shell opened before the install does not see it; new shells do. In my shell I refreshed PATH from the Machine and User values. System PATH was not edited beyond what winget does.
3. **Render**: 5 beats x 9 s (Text, Code, 5 boxes, 4 arrows), 55 animations, 45 s video, `--disable_caching`. Results: 1080x1920@30 = 48.5 s; 720x1280@30 = 35.4 s; 540x960@15 = 26.8 s. The ratio (about 1.1x video length) leaves a large margin; heavier custom scenes still fit in 5 min.
4. **Whisper word timestamps** (small, es): `0.00-0.22 Hoy (p 0.97)`, `0.22-0.48 vamos (0.99)`, `0.48-0.70 a (1.00)`, `0.70-0.82 ver (1.00)`, `0.82-1.06 cómo (0.93)`, `1.06-1.60 funciona (1.00)`. 120 words detected for the 120-word synthesized text. `base` gave near-identical timings.
5. **Claude CLI**:
   - In PowerShell 5.1 passing the schema inline fails (`--json-schema is not valid JSON`) because quotes are stripped for native commands. Via Python `subprocess` with an argv list it works, so the app should always call it that way.
   - `--tools ""` disables tools: asked to list its tools, the model answered `NONE`, `num_turns` 1, no permission denials.
   - Structured output uses 2 turns (`num_turns: 2`, `stop_reason: "tool_use"` in the envelope is normal).
   - Without `--strict-mcp-config --disable-slash-commands`, the scheduled run loaded the full user environment: 537,871 cache-creation tokens, 19.5 s, reported cost 2.15 USD (list basis; the plan is flat-rate, but it eats rate limit). With both flags: about 2,162 cache-creation tokens, 6.3 s total (4.0 s API), reported cost 0.0098 USD. Always pass them.
   - The scheduled run printed an MCP OAuth `issuer` warning on stderr; it is harmless (exit 0).
   - Other envelope fields: `total_cost_usd`, `usage`, `session_id`, `duration_ms`, `terminal_reason`, `permission_denials`.
6. Calls to claude in this spike: 4 completed (direct, tools check, scheduler x2) plus one rejected locally by the PowerShell quoting problem.

## Method notes

- Audio: synthesized with Windows `System.Speech`, voice `Microsoft Sabina Desktop` (es-MX), 46.3 s, Spanish text about database indexes (R3). Not committed.
- Render scene and scripts lived in `scripts/spikes/` and were deleted. Media was in the user's Temp folder and deleted.
- Task Scheduler task: `BSCode Spike Claude`, action `powershell.exe -File sched.ps1` running a Python wrapper that calls the claude argv above and writes stdout to a file. Registered and run via `Start-ScheduledTask`, then `Unregister-ScheduledTask`.

## Open items

- Real-take quality: the timings and confidence above come from clean synthetic speech. Verify with a real Edgar recording (S23 m4a/webm) in Task 20, including per-word probabilities against the 0.8 alignment threshold, and confirm `small` still stays under 3 min per 45 s (expected, given the 16.6 s margin).
- The synthetic voice is es-MX; confirm that Honduran-accented speech does not lower confidence.
- Test the argv unchanged on the final claude version before release, since the envelope shape is not versioned.

