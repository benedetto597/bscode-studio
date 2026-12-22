# Terminal art line — design (approved 2026-12-21)

## Intent

Turn any visual reference (image, GIF, video or a YouTube / Shorts / Reel / TikTok link) into a
vertical loop: terminal art on top, the Python that draws it being typed below, always in the
BSCode brand. The result is a normal draft; Edgar decides where and when it is published.

## Goals

- **Translate, not recreate:** every frame of the reference becomes characters, so the art always
  looks like the reference and works for any subject.
- **Seamless loops only:** no intro, no end card. The last frame flows into the first one, in the
  art and in the code window alike.
- **The brand lives inside the loop:** the bright parts of the art are written with the letters of
  `bscode.dev`; the name is also a constant of the visible script and the window title.
- **Only Python:** numpy + Pillow draw the frames. The script on screen is the script that runs.
- **Audio, four ways:** none (added in each app, like lyrics), the reference's own audio, a song
  link, or an uploaded file; the last three take the moment of the song to use.
- Always a draft in "Por revisar" with cover and texts. Nothing is published without approval.

Non-goals: recreating a scene from scratch, running code written by an LLM, Instagram's audio
library through the API (follow-up), using anybody's browser cookies.

## Constraints

Free tools only (yt-dlp, ffmpeg, numpy, Pillow). 1080x1920, 30 fps, 8-15 s. CPU only. Colors come
only from `brand.toml`. Personal data and tokens never reach the code or the logs.

## Approaches

1. **Direct numpy/Pillow renderer (chosen).** About 12,000 glyphs per frame through a glyph atlas:
   fast, deterministic, and literally "only Python".
2. HTML engine (Chromium), like lyrics: reuses the window CSS, but 12,000 spans per frame are too
   slow and the art would not be Python.
3. Recreating the scene procedurally with an LLM: more original, unreliable with people or complex
   scenes. Edgar picked translation.

## How it works

- **Reference -> loop.** The clip is sampled at 30 fps from the chosen second. The loop length
  (8-15 s) is the one whose end looks most like its start, then the seam is crossfaded. A clip
  shorter than 8 s is looped and repeated whole. A still gets periodic motion (sway, light sweep).
- **Crop.** The art area keeps the part of the frame with the most detail and motion.
- **Characters.** Dim cells use a density ramp; bright cells spell `bscode.dev` along the row.
- **Color.** Each cell keeps its hue family, mapped to brand colors: cool -> blue, green -> green,
  warm -> orange, highlights -> foreground, over the brand background.
- **Code window.** Same look as the lyrics window. The script is an endless scroll: after its last
  line comes line 1 again, so frame 0 already shows the end of the previous pass.
- **Script.** Built from a fixed template plus validated names. An author (Claude, reading one
  frame) may only supply names and post texts, never code. Without an author the names come from
  the title.
- **Audio.** The chosen moment is cut to the loop length and its seam is crossfaded.
- **Publishing.** With audio, Instagram and Facebook go through the API. Without audio they are a
  manual hand-off, exactly like lyrics, because the song is added in the app.
- **Links.** Only YouTube, Instagram and TikTok over https, one video, size and time limits. If a
  site refuses, the panel asks for the file instead.

## Left to the builder

Cell size, gamma, bloom, exact window metrics and the wording of hints.
