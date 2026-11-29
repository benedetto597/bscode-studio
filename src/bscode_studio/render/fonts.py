"""Scoped font registration for Pango text rendering.

On Windows every ``Text`` layout costs about 0.9 s *per font registered* with
``manimpango.register_font`` (measured: 0 fonts 0.04 s, 1 font 0.9 s, 4 fonts 3.5 s per
uncached Text), regardless of which font the text uses. So after the normal registration
(R17) the worker calls :func:`scope_fonts`: it unregisters everything and wraps
``manimpango.text2svg`` so that only the font files matching the text settings being
rendered (family + bold/regular) are registered during that call.

Files are matched by the naming convention ``<Family>-<Style>.ttf`` with the family
lowercased and stripped of spaces (``Inter-Bold.ttf`` -> "inter"; ``JetBrainsMonoNL-Regular.ttf``
-> "jetbrainsmononl" == "JetBrains Mono NL"). Settings that match no file fall back to
registering every font, so an odd brand never renders worse than before.
"""

from __future__ import annotations

from pathlib import Path

FONT_SUFFIXES = {".ttf", ".otf"}


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def index_fonts(brand_dir: Path) -> dict[tuple[str, bool], Path]:
    """Map (normalized family, is_bold) to the font file."""
    index: dict[tuple[str, bool], Path] = {}
    for path in sorted((Path(brand_dir) / "fonts").rglob("*")):
        if path.suffix.lower() not in FONT_SUFFIXES or not path.is_file():
            continue
        family, _, style = path.stem.partition("-")
        index[(_norm(family), "bold" in style.lower())] = path.resolve()
    return index


def is_bold(weight: object) -> bool:
    text = str(getattr(weight, "name", weight)).upper()
    return "BOLD" in text or text in {"700", "800", "900"}


def needed_fonts(settings, index: dict[tuple[str, bool], Path]) -> set[Path]:
    """Font files needed for these text settings; every font if one setting is unknown."""
    needed: set[Path] = set()
    for s in settings:
        path = index.get((_norm(str(s.font)), is_bold(s.weight)))
        if path is None:
            return set(index.values())
        needed.add(path)
    return needed


def scope_fonts(brand_dir: Path) -> None:
    """Register fonts on demand per ``text2svg`` call (see module docstring). Idempotent."""
    import manimpango

    if getattr(manimpango.text2svg, "_bscode_scoped", False):
        return
    index = index_fonts(brand_dir)
    if not index:
        return
    registered: set[Path] = set()

    def sync(wanted: set[Path]) -> None:
        for path in registered - wanted:
            manimpango.unregister_font(str(path))
        for path in wanted - registered:
            manimpango.register_font(str(path))
        registered.clear()
        registered.update(wanted)

    # Start from a clean slate: register_fonts() (R17) registered everything already.
    for path in index.values():
        try:
            manimpango.unregister_font(str(path))
        except Exception:  # noqa: BLE001  (not registered: nothing to undo)
            pass
    original = manimpango.text2svg

    def scoped(settings, *args, **kwargs):
        sync(needed_fonts(settings, index))
        return original(settings, *args, **kwargs)

    scoped._bscode_scoped = True  # type: ignore[attr-defined]
    manimpango.text2svg = scoped
