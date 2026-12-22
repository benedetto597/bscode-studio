"""The editor window: an endless scroll that types the script once per loop.

The program is a ring. After its last line comes line 1 again, so the frame at ``t = 0`` is the
same as the one at ``t = seconds`` and the video needs neither an intro nor an ending."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import DEEP, LINE, MUTED, tint
from bscode_studio.render.html.syntax import tokenize_lines
from bscode_studio.terminal_art.spec import NAME, H, W

MONO = "fonts/JetBrainsMono/JetBrainsMonoNL-Regular.ttf"
MONO_BOLD = "fonts/JetBrainsMono/JetBrainsMonoNL-Bold.ttf"

LEFT, TOP, WIDTH, HEIGHT = 36, 1254, 1008, 482
HEADER, RADIUS, GLOW = 62, 30, 44
LINE_H, FONT_PX = 44, 27
GUTTER = 76  # line numbers
CURSOR_ROW = 6  # rows above the line being typed; keeps it clear of the apps' captions
GAP_ROWS = 2  # empty rows between the end of the program and its next pass
MIN_LINE_WEIGHT = 7.0  # a blank line still takes as long as this many characters
SCROLL_SECONDS = 0.16


@dataclass(frozen=True)
class Typing:
    """When each row of the ring is typed. Row ``i`` runs from ``starts[i]`` to ``starts[i+1]``."""

    starts: np.ndarray
    chars: list[int]
    indents: list[int]

    def at(self, t: float) -> tuple[int, int, float]:
        """``(row, visible characters, scroll)`` at second ``t`` of the loop."""
        total = float(self.starts[-1])
        t = t % total
        row = min(int(np.searchsorted(self.starts, t, side="right")) - 1, len(self.chars) - 1)
        begin, end = float(self.starts[row]), float(self.starts[row + 1])
        slot = end - begin
        settle = min(SCROLL_SECONDS, slot * 0.35)
        x = min((t - begin) / settle, 1.0)
        scroll = row - 1 + x * x * (3 - 2 * x)
        typed = (t - begin - settle * 0.5) / max(slot * 0.86 - settle * 0.5, 1e-6)
        new = self.chars[row] - self.indents[row]
        shown = int(np.ceil(np.clip(typed, 0, 1) * new))
        return row, (self.indents[row] + shown) if shown else 0, scroll


def plan_typing(script: str, seconds: float) -> Typing:
    rows = script.rstrip("\n").split("\n") + [""] * GAP_ROWS
    chars = [len(r) for r in rows]
    indents = [len(r) - len(r.lstrip(" ")) for r in rows]
    weights = np.array(
        [max(c - i + 3.0, MIN_LINE_WEIGHT) for c, i in zip(chars, indents, strict=True)]
    )
    weights[-GAP_ROWS:] = 4.0
    starts = np.concatenate([[0.0], np.cumsum(weights) / weights.sum() * seconds])
    starts[-1] = seconds
    return Typing(starts, chars, indents)


class EditorWindow:
    def __init__(self, script: str, filename: str, seconds: float, brand_dir: Path, brand: Brand):
        self.brand = brand
        self.typing = plan_typing(script, seconds)
        self.rows = script.rstrip("\n").split("\n")
        self.ring = len(self.typing.chars)
        self.font = ImageFont.truetype(str(brand_dir / MONO), FONT_PX)
        self.bold = ImageFont.truetype(str(brand_dir / MONO_BOLD), FONT_PX)
        self.small = ImageFont.truetype(str(brand_dir / MONO), 22)
        self.char_w = self.font.getlength("0")
        self.surface = tint(brand.bg, brand.fg, 0.06)
        self.chrome = self._chrome(filename)
        self.body = (LEFT + 2, TOP + HEADER + 2, WIDTH - 4, HEIGHT - HEADER - RADIUS)
        self.plain = [self._row(i, active=False) for i in range(len(self.rows))]
        self.active = [self._row(i, active=True) for i in range(len(self.rows))]
        self.empty = self._blank(active=False)
        self.empty_active = self._blank(active=True)
        fade = np.clip((np.arange(self.body[3]) + 6) / 58, 0, 1) ** 1.3
        self.fade = fade[:, None, None].astype(np.float32)

    # --- static parts -----------------------------------------------------------------

    def _chrome(self, filename: str) -> Image.Image:
        """Window frame, title bar and shadow over the brand background (full canvas)."""
        b = self.brand
        box = (LEFT, TOP, LEFT + WIDTH, TOP + HEIGHT)
        canvas = Image.new("RGB", (W, H), b.bg)
        halo = Image.new("L", (W, H), 0)
        ImageDraw.Draw(halo).rounded_rectangle(box, RADIUS, fill=70)
        canvas.paste(Image.new("RGB", (W, H), b.accent), mask=halo.filter(_blur(GLOW)))
        scale = 3  # Pillow does not antialias rounded corners
        big = (WIDTH * scale, HEIGHT * scale)
        mask = Image.new("L", big, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, big[0] - 1, big[1] - 1), RADIUS * scale, fill=255
        )
        panel = Image.new("RGB", big, tint(b.bg, b.accent, 0.55))
        inner = Image.new("L", big, 0)
        ImageDraw.Draw(inner).rounded_rectangle(
            (2 * scale, 2 * scale, big[0] - 2 * scale - 1, big[1] - 2 * scale - 1),
            (RADIUS - 2) * scale,
            fill=255,
        )
        panel.paste(Image.new("RGB", big, self.surface), mask=inner)
        header = Image.new("RGB", (big[0], HEADER * scale), tint(DEEP, b.bg, 0.5))
        panel.paste(header, (0, 0), inner.crop((0, 0, big[0], HEADER * scale)))
        ImageDraw.Draw(panel).rectangle(
            (2 * scale, HEADER * scale, big[0] - 2 * scale, HEADER * scale + scale), fill=LINE
        )
        size, area = (WIDTH, HEIGHT), Image.Resampling.LANCZOS
        canvas.paste(panel.resize(size, area), (LEFT, TOP), mask.resize(size, area))

        draw = ImageDraw.Draw(canvas)
        mid = TOP + HEADER // 2
        dots = Image.new("RGB", (120 * scale, 24 * scale), tint(DEEP, b.bg, 0.5))
        for i, color in enumerate((b.warn, b.accent, b.accent2)):
            x = (12 + 31 * i) * scale
            ImageDraw.Draw(dots).ellipse(
                (x - 9 * scale, 3 * scale, x + 9 * scale, 21 * scale), fill=color
            )
        canvas.paste(dots.resize((120, 24), area), (LEFT + 26, mid - 12))
        title = ((NAME, tint(b.accent, b.fg, 0.35)), ("/", MUTED), (filename, b.fg))
        x = LEFT + (WIDTH - self.small.getlength("".join(p for p, _ in title))) / 2
        for text, color in title:
            draw.text((x, mid), text, font=self.small, fill=color, anchor="lm")
            x += self.small.getlength(text)
        badge = (LEFT + WIDTH - 84, mid - 17, LEFT + WIDTH - 28, mid + 17)
        draw.rounded_rectangle(
            badge, 9, fill=tint(b.bg, b.accent, 0.14), outline=tint(b.bg, b.accent, 0.5), width=2
        )
        draw.text(
            (LEFT + WIDTH - 56, mid),
            "PY",
            font=self.small,
            fill=tint(b.accent, b.fg, 0.5),
            anchor="mm",
        )
        return canvas

    def _blank(self, *, active: bool) -> np.ndarray:
        """One empty row; the active one carries the blue highlight of the lyrics window."""
        base = Image.new("RGB", (WIDTH - 4, LINE_H), self.surface)
        if active:
            fall = np.linspace(1, 0, WIDTH - 4) ** 1.4
            glow = Image.fromarray(np.uint8(np.tile(fall * 78, (LINE_H, 1))))
            base.paste(Image.new("RGB", base.size, self.brand.accent), mask=glow)
            ImageDraw.Draw(base).rectangle((0, 0, 4, LINE_H), fill=self.brand.accent)
        return np.asarray(base).astype(np.float32)

    def _row(self, i: int, *, active: bool) -> np.ndarray:
        b = self.brand
        img = Image.fromarray(np.uint8(self._blank(active=active)))
        draw = ImageDraw.Draw(img)
        mid = LINE_H // 2
        number = tint(b.accent, b.fg, 0.5) if active else tint(b.bg, MUTED, 0.75)
        draw.text((GUTTER - 22, mid), str(i + 1), font=self.small, fill=number, anchor="rm")
        colors = {
            "b-kw": b.accent,
            "b-fn": tint(b.accent, b.fg, 0.5),
            "b-str": b.accent2,
            "b-num": b.warn,
            "b-com": MUTED,
        }
        col = 0
        for token in self._tokens(i):
            font = self.bold if token.cls == "b-kw" else self.font
            pos = (GUTTER + col * self.char_w, mid)
            draw.text(pos, token.text, font=font, fill=colors.get(token.cls, b.fg), anchor="lm")
            col += len(token.text)
        return np.asarray(img).astype(np.float32)

    def _tokens(self, i: int):
        if not hasattr(self, "_token_rows"):
            self._token_rows = tokenize_lines("\n".join(self.rows), "python")
        return self._token_rows[i]

    # --- one frame --------------------------------------------------------------------

    def draw(self, canvas: np.ndarray, t: float) -> None:
        """Paint the scrolling code of second ``t`` on ``canvas`` (H, W, 3 uint8)."""
        x, y, w, h = self.body
        row, shown, scroll = self.typing.at(t)
        body = np.empty((h, w, 3), np.float32)
        body[:] = self.empty[0, 0]
        for back in range(CURSOR_ROW + 3):
            index = row - back
            top = round(10 + (CURSOR_ROW + index - scroll) * LINE_H)
            if top >= h or top + LINE_H <= 0:
                continue
            ring = index % self.ring
            strip = self._strip(ring, typing=back == 0, shown=shown)
            a, z = max(top, 0), min(top + LINE_H, h)
            body[a:z] = strip[a - top : z - top]
        surface = self.empty[0, 0]
        body = surface + (body - surface) * self.fade
        canvas[y : y + h, x : x + w] = np.round(body).astype(np.uint8)

    def _strip(self, ring: int, *, typing: bool, shown: int) -> np.ndarray:
        is_code = ring < len(self.rows)
        if not typing:
            return self.plain[ring] if is_code else self.empty
        strip = self.empty_active.copy()
        edge = round(GUTTER + shown * self.char_w)
        if is_code:
            strip[:, :edge] = self.active[ring][:, :edge]
        caret = _rgb(self.brand.fg)
        strip[7 : LINE_H - 7, edge + 1 : edge + 4] = caret
        return strip


def _blur(radius: float) -> ImageFilter.GaussianBlur:
    return ImageFilter.GaussianBlur(radius)


def _rgb(value: str) -> np.ndarray:
    return np.array([int(value[i : i + 2], 16) for i in (1, 3, 5)], np.float32)
