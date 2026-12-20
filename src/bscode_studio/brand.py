"""Brand: colors, font families and handle, loaded from ``brand/brand.toml``."""

from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)

# The app runs as an editable install (see R8), so the repo's brand/ dir is the default.
DEFAULT_BRAND_DIR = Path(__file__).resolve().parents[2] / "brand"

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_COLOR_FIELDS = ("bg", "fg", "accent", "accent2", "warn")
_REGISTERED: set[Path] = set()


@dataclass(frozen=True)
class Brand:
    bg: str = "#0d1117"
    fg: str = "#e6edf3"
    accent: str = "#2f81f7"
    accent2: str = "#3fb950"
    warn: str = "#f0883e"
    font_sans: str = "Inter"
    font_mono: str = "JetBrains Mono NL"
    font_serif: str = "Noto Serif"
    font_display: str = "Anton"
    handle: str = "@bscodedev"
    logo: str = "logo.png"  # relative to the brand dir

    def __post_init__(self) -> None:
        for name in _COLOR_FIELDS:
            value = getattr(self, name)
            if not isinstance(value, str) or not _HEX_RE.match(value):
                raise ValueError(f"brand color {name}={value!r} is not #rrggbb")

    def prompt_colors(self) -> str:
        """Color line for author prompts (same shape as DEFAULT_BRAND_COLORS)."""
        return (
            f"background {self.bg}, foreground {self.fg}, accent {self.accent}, "
            f"secondary accent {self.accent2}, warning {self.warn}"
        )


def load_brand(path: Path) -> Brand:
    """Parse brand.toml; missing keys keep the defaults, bad colors raise ValueError."""
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    colors = data.get("colors", {})
    fonts = data.get("fonts", {})
    values: dict[str, str] = {name: colors[name] for name in _COLOR_FIELDS if name in colors}
    for key in ("sans", "mono", "serif", "display"):
        if key in fonts:
            values[f"font_{key}"] = fonts[key]
    for key in ("handle", "logo"):
        if key in data:
            values[key] = data[key]
    known = {f.name for f in fields(Brand)}
    return Brand(**{k: v for k, v in values.items() if k in known})


def register_fonts(brand_dir: Path) -> None:
    """Register every TTF/OTF under ``brand_dir/fonts`` with Pango. Idempotent."""
    import manimpango  # lazy: only render paths need Pango

    font_dir = Path(brand_dir) / "fonts"
    for path in sorted(font_dir.rglob("*")):
        if path.suffix.lower() not in {".ttf", ".otf"} or not path.is_file():
            continue
        key = path.resolve()
        if key in _REGISTERED:
            continue
        if manimpango.register_font(str(key)) is False:
            log.warning("could not register font %s; Pango will fall back", path.name)
            continue
        _REGISTERED.add(key)
