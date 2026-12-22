# Generated scenes: centred, larger, readable on a phone

**Asked by the user (2026-12-22):** the generated Shorts look too small and off-centre on a
phone: chips under a keyword, comparison table, code, concept flow and the closing card with
the logo. Everything must be centred, large, readable and well adapted.

## Cause

`.zone` (render/html/static/base.css) is 448x428 px at `top: 124; left: 28; right: 64`: the
scenes sit in the upper 58 % of the screen, 18 px left of the centre, and every size was tuned
to that small box. Captions sit at 60-65 % of the height, right below it, and nothing uses the
rest of the screen.

## Decisions (design space 540x960 CSS px; the video is 2x)

| Item | Before | Now |
|---|---|---|
| Content zone | x 28..476, y 124..552 (448x428) | x 36..504, y 136..664 (**468x528**), centre (270, 400) |
| Section pill | top 76, font 11 | top 84, font 15 |
| Captions (ASS `MarginV`) | 680 | **460**: one line at y 684..730, under the zone and above the apps' own text |
| Probe limits (last frame, camera drift 1.035 included) | x 0..486, y 77..557 | x 24..516, y 120..672 |
| Smallest text of any scene | 10 px | **15 px** |

Minimum sizes with typical content / with the longest strings the schema allows:

| Scene | Text | Typical | Longest |
|---|---|---|---|
| title_card | kicker / affix / serif line / ribbon | 18 / 44 / 36-48 / 20 | 16 / 40 / 34 (wraps) / 18 |
| keyword | word / chips | 90 (8 letters) / 26 | fits 468 / 24 |
| concept_flow, converge | hero / label / sub / kicker | 40 / 22 / 17 / 17 | 28 / 20 / 16 / 16 |
| concept_flow, zigzag | label / sub | 26 (up to 3 boxes), 22 (4-5) / 17 | 20 / 16 |
| code_reveal | code / line number / file name / note | fits the longest line, up to 26 / 15 / 16 / 18 | 16 / 15 / 15 / 16 |
| terminal | lines / title | fits the longest line, up to 26 / 16 | 16 / 15 |
| array_steps | title / tagline / value / index / label | 40 / 28 / 34 / 16 / 17 | 30 / 24 / 18 / 15 / 15 |
| stat | number / unit / label | 96 (1), 72 (2), 56 (3) / 28 / 18 | fits / 24 / 16 |
| compare | header / row label / cell / mark | 26 / 18 / 24 / 32 | 22 / 17 / 20 / 24 |
| list | title / label / tag / number | 38 / 24 / 16 / 20 | 30 / 20 / 15 / 18 |
| cta | logo / "BSCode" / handle / repo / button | 168 box / 76 / 28 / 19 / 28 (320x76) | repo 17 on two lines |

- Text that does not fit first shrinks to the minimum of its row and then wraps; it is never
  cut or shown with "…".
- Content is centred in both axes; a scene with few elements grows to use the height instead of
  leaving a small block in the middle.
- Same style, colours, fonts and animations. The step order and timing do not change.
- `custom` scenes: the prompt gets the new box (468 x 528), body text 20 px or more and 44 px
  or more for the main word; the probe refuses text under 15 px ("text too small").
- Lyrics: the window is centred (`left: 42px`) and its secondary text is 15 px or more.

## Out of scope

Published videos, the terminal-art line, changing the captions' font size, storyboard limits.
