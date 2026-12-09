"""Lyrics-as-code video: an editor window that types each code line when its lyric is sung.

Rendered frame by frame with Pillow and piped to ffmpeg; the video is silent on purpose
(the song is added in each app from its licensed library)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Comment, Keyword, Name, Number, Operator, String, Token

from bscode_studio.lyrics.code import LyricsCode, Style
from bscode_studio.lyrics.fragment import Fragment

W, H, FPS = 1080, 1920, 30
PANEL_X0, PANEL_X1 = 44, 972  # right edge clears the TikTok/Reels action column
CODE_SIZE, LINE_H = 38, 66
GUTTER = 92
PAD = 28
BAR_H = 64
CHAR_SECONDS = 0.055
BLINK = 0.5


@dataclass(frozen=True)
class Theme:
    bg: str
    panel: str
    border: str
    text: str
    muted: str
    keyword: str
    string: str
    number: str
    comment: str
    function: str
    operator: str
    accent: str


THEMES: dict[Style, Theme] = {
    "sql": Theme(
        bg="#11111b",
        panel="#1e1e2e",
        border="#313244",
        text="#cdd6f4",
        muted="#6c7086",
        keyword="#cba6f7",
        string="#a6e3a1",
        number="#fab387",
        comment="#7f849c",
        function="#89b4fa",
        operator="#89dceb",
        accent="#cba6f7",
    ),
    "editor": Theme(
        bg="#010409",
        panel="#0d1117",
        border="#30363d",
        text="#c9d1d9",
        muted="#6e7681",
        keyword="#ff7b72",
        string="#a5d6ff",
        number="#79c0ff",
        comment="#8b949e",
        function="#d2a8ff",
        operator="#ff7b72",
        accent="#ffa657",
    ),
}

HOOK = {
    "es": {
        "sql": "pero la letra es SQL",
        "python": "pero la letra es Python",
        "javascript": "pero la letra es código",
    },
    "en": {
        "sql": "but the lyrics are SQL",
        "python": "but the lyrics are Python",
        "javascript": "but the lyrics are code",
    },
}


def _color(theme: Theme, ttype) -> str:
    if ttype in Comment:
        return theme.comment
    if ttype in String:
        return theme.string
    if ttype in Number:
        return theme.number
    if ttype in Keyword or ttype in Name.Builtin or ttype in Token.Keyword:
        return theme.keyword
    if ttype in Name.Function or ttype in Name.Class:
        return theme.function
    if ttype in Operator:
        return theme.operator
    return theme.text


def color_runs(code: LyricsCode, theme: Theme) -> list[list[tuple[str, str]]]:
    """Per code line, the (text, color) runs pygments gives it."""
    lexer = get_lexer_by_name(code.language)
    source = "\n".join(line.code for line in code.lines)
    rows: list[list[tuple[str, str]]] = [[]]
    for ttype, value in lex(source, lexer):
        parts = value.split("\n")
        for k, part in enumerate(parts):
            if k:
                rows.append([])
            if part:
                rows[-1].append((part, _color(theme, ttype)))
    rows = rows[: len(code.lines)]
    while len(rows) < len(code.lines):
        rows.append([])
    return rows


def type_schedule(code: LyricsCode, fragment: Fragment) -> list[tuple[float, float]]:
    """(start, end) typing window per code line; lines of one lyric split its slot."""
    lyric_t = [ln.t for ln in fragment.lines]
    out: list[tuple[float, float]] = []
    by_lyric: dict[int, list[int]] = {}
    for idx, line in enumerate(code.lines):
        by_lyric.setdefault(line.lyric, []).append(idx)
    windows: dict[int, tuple[float, float]] = {}
    for lyric, idxs in by_lyric.items():
        start = lyric_t[lyric]
        nxt = lyric_t[lyric + 1] if lyric + 1 < len(lyric_t) else fragment.duration
        slot = max(nxt - start, 0.4) / len(idxs)
        for k, idx in enumerate(idxs):
            s = start + k * slot
            chars = max(len(code.lines[idx].code), 1)
            windows[idx] = (s, s + min(slot * 0.85, chars * CHAR_SECONDS))
    for idx in range(len(code.lines)):
        out.append(windows[idx])
    return out


def _font(brand_dir: Path, bold: bool, size: int, family: str = "mono") -> ImageFont.FreeTypeFont:
    style = "Bold" if bold else "Regular"
    if family == "mono":
        path = brand_dir / "fonts" / "JetBrainsMono" / f"JetBrainsMonoNL-{style}.ttf"
    else:
        path = brand_dir / "fonts" / "Inter" / f"Inter-{style}.ttf"
    return ImageFont.truetype(str(path), size)


class _Painter:
    def __init__(
        self,
        code: LyricsCode,
        fragment: Fragment,
        style: Style,
        artist: str,
        title: str,
        language: str,
        handle: str,
        brand_dir: Path,
    ) -> None:
        self.code, self.theme = code, THEMES[style]
        self.rows = color_runs(code, self.theme)
        self.sched = type_schedule(code, fragment)
        self.mono = _font(brand_dir, False, CODE_SIZE)
        self.small = _font(brand_dir, False, 26)
        self.credit_font = _font(brand_dir, False, 28, "sans")
        self.hook_font = _font(brand_dir, True, 58, "sans")
        self.sub_font = _font(brand_dir, False, 36, "sans")
        self.char_w = self.mono.getlength("M")
        n = len(code.lines)
        panel_h = BAR_H + PAD * 2 + n * LINE_H
        self.y0 = max(330, (H - panel_h) // 2 - 40)
        self.y1 = self.y0 + panel_h
        self.title = f"«{title}»"
        lang = "en" if language.lower().startswith("en") else "es"
        self.hook = HOOK[lang][code.language]
        self.credit = f"{title} · {artist}"
        self.handle = handle if handle.startswith("@") else f"@{handle}"
        self.base = self._base()

    def _center(self, draw: ImageDraw.ImageDraw, text: str, y: int, font, fill: str) -> None:
        w = draw.textlength(text, font=font)
        draw.text(((PANEL_X0 + PANEL_X1 - w) / 2, y), text, font=font, fill=fill)

    def _base(self) -> Image.Image:
        th = self.theme
        img = Image.new("RGB", (W, H), th.bg)
        d = ImageDraw.Draw(img)
        self._center(d, self.title, self.y0 - 170, self.hook_font, th.text)
        self._center(d, self.hook, self.y0 - 96, self.sub_font, th.accent)
        d.rounded_rectangle(
            (PANEL_X0, self.y0, PANEL_X1, self.y1),
            radius=22,
            fill=th.panel,
            outline=th.border,
            width=2,
        )
        d.line((PANEL_X0, self.y0 + BAR_H, PANEL_X1, self.y0 + BAR_H), fill=th.border, width=2)
        for k, col in enumerate(("#ff5f57", "#febc2e", "#28c840")):
            cx, cy = PANEL_X0 + 34 + k * 30, self.y0 + BAR_H // 2
            d.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=col)
        self._center(d, self.code.filename, self.y0 + BAR_H // 2 - 16, self.small, th.muted)
        self._center(d, self.credit, self.y1 + 40, self.credit_font, th.muted)
        self._center(d, self.handle, self.y1 + 84, self.small, th.muted)
        return img

    def frame(self, t: float) -> bytes:
        img = self.base.copy()
        d = ImageDraw.Draw(img)
        th = self.theme
        cursor: tuple[float, float] | None = None
        typing = False
        x_code = PANEL_X0 + GUTTER
        for i, (runs, (s, e)) in enumerate(zip(self.rows, self.sched, strict=True)):
            y = self.y0 + BAR_H + PAD + i * LINE_H
            if t < s:
                break
            total = len(self.code.lines[i].code)
            shown = total if t >= e else int(total * (t - s) / max(e - s, 1e-6))
            typing = typing or t < e
            num = str(i + 1)
            d.text((x_code - 26 - self.char_w * len(num), y), num, font=self.mono, fill=th.muted)
            x, left = float(x_code), shown
            for text, color in runs:
                if left <= 0:
                    break
                piece = text[:left]
                d.text((x, y), piece, font=self.mono, fill=color)
                x += self.char_w * len(piece)
                left -= len(piece)
            cursor = (x_code + self.char_w * shown, y)
        if cursor and (typing or int(t / BLINK) % 2 == 0):
            cx, cy = cursor
            d.rectangle(
                (cx + 2, cy + 4, cx + 2 + self.char_w * 0.55, cy + CODE_SIZE + 6), fill=th.text
            )
        return img.tobytes()


def render_lyrics_video(
    code: LyricsCode,
    fragment: Fragment,
    style: Style,
    out: Path,
    *,
    artist: str,
    title: str,
    language: str,
    handle: str,
    brand_dir: Path,
    fps: int = FPS,
) -> Path:
    painter = _Painter(code, fragment, style, artist, title, language, handle, brand_dir)
    frames = max(int(round(fragment.duration * fps)), fps)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-movflags",
        "+faststart",
        str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for n in range(frames):
            proc.stdin.write(painter.frame(n / fps))
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg failed: {err.strip()[-400:]}")
    return out


def render_lyrics_frame(
    code: LyricsCode,
    fragment: Fragment,
    style: Style,
    out: Path,
    *,
    artist: str,
    title: str,
    language: str,
    handle: str,
    brand_dir: Path,
) -> Path:
    """The fully typed last frame (thumbnail / poster)."""
    painter = _Painter(code, fragment, style, artist, title, language, handle, brand_dir)
    Image.frombytes("RGB", (W, H), painter.frame(fragment.duration + 10)).save(out)
    return out
