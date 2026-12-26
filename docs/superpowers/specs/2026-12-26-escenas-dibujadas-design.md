# Drawn scenes — design (approach approved 2026-12-26)

## Intent

Edgar shared three Shorts of another channel and asked for drafts that look like that, with and
without AI pictures, always in the BSCode palette. What makes them work is not photos: they draw the
objects they talk about (keys, chips, memories that fill up, gauges, charts) and something changes
almost every second, on the word being said.

Our 39 educational drafts had 232 scenes: `concept_flow` 68, `custom` 0, about six scenes of 6.8 s
each. Text in boxes, few changes per scene.

## Goals

- Every new draft, from the nightly batch or from the panel, shows drawn objects that move.
- The author only chooses pieces and actions. The studio places and draws them, so nothing overlaps,
  leaves the frame or goes off brand.
- No picture quota for any of this. AI pictures become one more piece of the scene.
- Captions show a short phrase with the word being said highlighted.
- The scenes of drafts written before this keep rendering exactly as they did.

Non-goals: copying the layout, colours or logo of the reference channel; news screenshots or quotes
written by the author (it could invent them); AI voices; free drawing by the author on every scene.

## Approaches

1. **A library of pieces drawn by the studio (chosen by Edgar).** Even look, no quota, always valid.
   A piece that is missing has to be added.
2. Remake one draft first and decide after seeing it. Slower start, same end.
3. The author draws each scene freely (`custom` for everything). More variety, more Claude quota, uneven
   style, and scenes that fail the checks fall back to a text card.

## Pieces

About fifty line drawings in a 120x120 box, one file each, coloured only through the piece's tone
(accent, green, orange, grey). Some are alive on their own (fans turn, lights blink). Some can fill:
memory, battery, disk, database, server, stack, queue, gauge.

## New scenes

- **`scene`**: one to three rows of up to three pieces, each with a label and an optional note, and
  three to eight steps on the voice: `show`, `link`, `send` (a piece travels), `fill`, `mark` (check,
  cross, warning), `focus` (the camera moves in and the rest dims), `say` (speech bubble) and `tag` (the
  conclusion, below).
- **`chart`**: curves that draw themselves, by shape (`quadratic`, `log`...) when it is a concept or by
  points when the figures are real; or bars.
- **`timeline`**: two to five dated moments on a line.
- **`versus`**: two sides, each with its piece, level, points and verdict.

`title_card`, `keyword` and each `stat` card accept an optional piece.

## Rhythm

The author is told to use at least two drawn scenes, at most one `concept_flow`, and never the same
kind twice in a row (`scene` may repeat). A storyboard that is valid but breaks this goes back once with
the reasons; if the second one still breaks it, it is used anyway. A draft is never lost over style.

## Captions

Phrases of up to five words or 22 characters, what fits on one line at this size. Said words white, the current one in the accent, the rest
grey; key terms keep the accent once said. One line, same place as before. The `.srt` files do not change.

## AI pictures

- Opening card: full frame, as now.
- `keyword` and `stat`: a framed picture above the text, not a dark background.
- `scene`: the picture replaces the drawing of the main piece (`hero`), inside the diagram.
- Pictures are still made vertical with the subject in the upper third: only the crop changes, so the ones
  that already exist and the uploaded ones keep working.

## Constraints

- Same rules for every scene: centred in the 468x528 zone, nothing clipped, text of 15 px or more, the
  same second always gives the same frame.
- Figures on screen must be real or clearly conceptual (a curve without numbers).
- The prompt travels as a Windows command line: the longest retry stays under 29000 characters.
- Public repo: no personal data, no third-party images.

## Later

Technology logos (Python, Git...) in brand colours. Simple Icons is CC0-1.0 (checked 2026-12-26 through
GitHub); the trademarks still belong to their owners. Not in this change.
