# Terminal art: the program on screen really runs

## Why

The script shown in the video imported a `terminal` module that only exists inside the Studio, so
nobody could run it. Edgar wants art that can be reproduced in a real terminal: the code on screen
is complete, it works, and it plays the reference as animated ASCII, faithful to the original.

## What changes

- The script needs Python and Pillow, nothing else. It opens one file beside it
  (`<func>.webp` for a clip, `<func>.png` for an image), prints ANSI 24-bit color text and loops
  until Ctrl+C. It adapts to the size of the terminal.
- `func(t)` returns the exact text printed at second `t`. The Studio calls that same function and
  draws that text, character by character and color by color. Only the edge fade, the glow and the
  editor window are added in the video.
- Work that a short script cannot do is done before, in `bake.py`: crop, loop, light balance and
  brand colors. The baked file is already the picture to print; the script only turns it into text.
- Grid: 135 x 77 cells of 8 x 16 px (terminal cells are 1:2), 1080 x 1232 px.

Unchanged: loops only, `bscode.dev` woven in the bright areas, brand palette, sound options, always
a draft, one script per draft typed once per loop.

## The programs

Names (`func`, `subject`), the media name and `SECONDS` are the only variable parts. Lines have at
most 57 characters with the longest names.

Clip:

```python
# bscode.dev | pip install pillow
from os import system
from shutil import get_terminal_size
from time import time

from PIL import Image

FPS = 30
RAMP = "   .:-=+*"
NAME = "bscode.dev"
W, H = get_terminal_size()
COLS = min(W, (H - 1) * 7 // 4)
ROWS = COLS * 4 // 7
llama = Image.open("vela.webp")


def vela(t):
    llama.seek(int(t * FPS) % llama.n_frames)
    img = llama.convert("RGB").resize((COLS, ROWS), 4)
    pixel, out = img.load(), "\x1b[H"
    for y in range(ROWS):
        for x in range(COLS):
            r, g, b = pixel[x, y]
            c = NAME[(x + 7 * y) % len(NAME)]
            if max(r, g, b) < 180:
                c = RAMP[max(r, g, b) * len(RAMP) // 180]
            out += f"\x1b[48;2;{r//2};{g//2};{b//2}m"
            out += f"\x1b[38;2;{r};{g};{b}m{c}"
        out += "\x1b[0m\n"
    return out


if __name__ == "__main__":
    system("cls || clear")
    while True:
        print(vela(time()), end="", flush=True)
```

Still: the same, except for `from math import cos, sin, tau`, `SECONDS = 10` instead of `FPS`,
`llama = Image.open("vela.png").convert("RGB")` and this body:

```python
def vela(t):
    a = tau * t / SECONDS
    dx, dy = 24 + 24 * sin(a), 24 + 24 * cos(a)
    box = (dx, dy, dx + 492, dy + 568)
    img = llama.resize((COLS, ROWS), 4, box)
    pixel, out = img.load(), "\x1b[H"
    for y in range(ROWS):
        for x in range(COLS):
            ola = 0.8 + cos(2 * a - 0.05 * (x + y)) / 5
            r, g, b = (int(v * ola) for v in pixel[x, y])
            ...  # as in the clip
```

The PNG is 540 x 616; the box is 48 px smaller, so the view drifts in a circle.

## Baking (`terminal_art/bake.py`)

`bake(frames, brand)` takes `(n, h, w, 3)` uint8 and returns the same shape, uint8. `k` is the
number of pixels per cell column (1 for a clip of 135 x 154, 4 for a still of 540 x 616).

```python
val = 0.5 * (rgb @ LUMA) + 0.5 * rgb.max(-1)      # a saturated orange is as bright as it looks
if on_paper(val): val = 1 - val                   # white background -> dark mode
lo, hi = np.percentile(val[:: max(1, n // 40)], [2, 99.7]); lo = min(lo, 0.12)
v = clip((val - lo) / max(hi - lo, 0.15), 0, 1)
v = v ** clip(log(0.30) / log(max(v.mean(), 1e-3)), 0.75, 1.5)   # one curve per loop: no flicker

def smooth(a, r):                                 # flat areas become flat, edges stay
    m = box_blur(a, r); e = clip(abs(a - m) / 0.07, 0, 1) ** 2
    return m + (a - m) * e
a = smooth(smooth(v, k), 3 * k)                   # per frame (in blocks: memory)
d = 0.6 * (a - box_blur(a, 10 * k)) + 0.7 * (a - box_blur(a, 2 * k))
holes = maximum(closing(v, 2 * k) - v - 0.05, 0)  # eyes, mouths, thin gaps: one cell or less
light = clip(a + maximum(d, 0) + 0.35 * minimum(d, 0) - 2 * holes, 0, 1) ** 0.6

r, g, b = box_blur(rgb channels, k)
hue weights over warn / accent2 / accent: as in kit.brand (centres 25, 125, 215 degrees, cos ** 4)
vivid = clip(((top - low) / (top + 0.03) - 0.12) / 0.25, 0, 1)
pale = accent + (fg - accent) * clip((light - 0.45) / 0.35, 0, 1)
tone = vivid * (weights @ families) + (1 - vivid) * pale           # colors in 0..1
tone += (1 - tone) * 0.18 * clip((light - 0.85) / 0.15, 0, 1)
tone /= tone.max(-1)
pixel = tone * light * 255 + 2 * bg * (1 - light) ** 3             # emptiness = brand background
```

The clip is saved as a lossless animated WebP with one stored frame per video frame
(`duration=33, loop=0, lossless=True, quality=60, method=2, kmin=0, kmax=0`). libwebp merges
identical neighbours, so a repeated frame gets one invisible bit changed: `n_frames` must equal the
frames of the loop. On a clip, `Loop.seconds` must be `n_frames / FPS`.

## Rendering

`Scene(script, brand_dir)` runs the program in its folder with `COLUMNS=135` and `LINES=79`, with a
module name other than `__main__`, and restores the folder and the environment right away. It offers
`frames`, `fps`, `seconds`, `text(i)`, `grid(i) -> (chars, fg, bg)`, `frame(i)`, `ordered()` and
`close()`. `text(i)` calls the function at `((i % frames) + 0.5) / fps`: the middle of the frame, so
rounding never picks the neighbour. The media object of the script is not thread-safe: texts are
produced one at a time, in order; parsing and drawing may use threads.

## Existing drafts

Every rebuild writes the script and the media again, so an old draft gets the new program when it
is rebuilt. Videos already made do not change.

## Limits

One character is the smallest mark: a detail smaller than 1/135 of the width only shows as a darker
or brighter cell. A full-size terminal needs about 135 x 78 characters; smaller ones get a smaller
picture. Measured in a Windows console at full size: 39 frames per second for a clip, 28 for a still
(late frames are skipped, the speed of the scene does not change).
