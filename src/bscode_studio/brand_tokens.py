"""CSS design tokens shared by the scene engine, the cover and the panel.

Every color comes from ``brand.toml`` or is a mix of two brand colors, plus three
fixed neutrals (deep edge, muted text, hairline) that belong to the same dark palette.
"""

from __future__ import annotations

from bscode_studio.brand import Brand

DEEP = "#05070a"
MUTED = "#8b949e"
LINE = "#30363d"

_ACCENTS = {"blue": "accent", "green": "accent2", "orange": "warn"}

# (family attribute, relative file, weight, style)
_FACES = (
    ("font_sans", "Inter/Inter-Regular.ttf", 400, "normal"),
    ("font_sans", "Inter/Inter-Bold.ttf", 700, "normal"),
    ("font_mono", "JetBrainsMono/JetBrainsMonoNL-Regular.ttf", 400, "normal"),
    ("font_mono", "JetBrainsMono/JetBrainsMonoNL-Bold.ttf", 700, "normal"),
    ("font_serif", "NotoSerif/NotoSerif-Italic.ttf", 400, "italic"),
)


def tint(hex_a: str, hex_b: str, t: float) -> str:
    """Mix ``hex_a`` toward ``hex_b``: ``t=0`` is ``hex_a``, ``t=1`` is ``hex_b``."""
    a = [int(hex_a[i : i + 2], 16) for i in (1, 3, 5)]
    b = [int(hex_b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b, strict=True))


def accent_hex(brand: Brand, accent: str) -> str:
    """Storyboard accent name (blue|green|orange) to a brand color; unknown -> accent."""
    return getattr(brand, _ACCENTS.get(accent, "accent"))


def css_tokens(brand: Brand) -> str:
    """A ``:root{...}`` block with the color and font variables."""
    tokens = {
        "--bg": brand.bg,
        "--deep": DEEP,
        "--fg": brand.fg,
        "--muted": MUTED,
        "--line": LINE,
        "--surface": tint(brand.bg, brand.fg, 0.06),
        "--accent": brand.accent,
        "--accent-2": brand.accent2,
        "--warn": brand.warn,
        "--accent-tint": tint(brand.accent, brand.fg, 0.5),
        "--sans": f'"{brand.font_sans}", system-ui, sans-serif',
        "--mono": f'"{brand.font_mono}", ui-monospace, monospace',
        "--serif": f'"{brand.font_serif}", Georgia, serif',
        "--display": (
            f'"{brand.font_display}", system-ui, sans-serif'
            if brand.font_display == brand.font_sans
            else f'"{brand.font_display}", "{brand.font_sans}", sans-serif'
        ),
    }
    body = "\n".join(f"  {k}: {v};" for k, v in tokens.items())
    return f":root {{\n{body}\n}}\n"


def font_faces(brand: Brand, url_prefix: str) -> str:
    """``@font-face`` rules for the bundled fonts, served under ``url_prefix``."""
    prefix = url_prefix.rstrip("/")
    return "".join(
        f'@font-face {{ font-family: "{getattr(brand, attr)}"; '
        f'src: url("{prefix}/{rel}") format("truetype"); '
        f"font-weight: {weight}; font-style: {style}; font-display: block; }}\n"
        for attr, rel, weight, style in _FACES
    )
