from __future__ import annotations

import dataclasses
import re as _re
from pathlib import Path

import pytest

from bscode_studio import brand as brand_mod
from bscode_studio.brand import DEFAULT_BRAND_DIR, Brand, load_brand, register_fonts
from bscode_studio.brand_tokens import accent_hex, css_tokens, font_faces, tint


def test_repo_brand_toml_has_the_defaults_and_handle():
    b = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    assert b == Brand(
        bg="#0d1117",
        fg="#e6edf3",
        accent="#2f81f7",
        accent2="#3fb950",
        warn="#f0883e",
        font_sans="Inter",
        font_mono="JetBrains Mono NL",
        handle="@bscodedev",
    )


def test_missing_keys_fall_back_to_defaults(tmp_path: Path):
    p = tmp_path / "brand.toml"
    p.write_text('handle = "@x"\n[colors]\naccent = "#123456"\n', encoding="utf-8")
    b = load_brand(p)
    assert b.handle == "@x" and b.accent == "#123456"
    assert b.bg == Brand().bg and b.font_mono == Brand().font_mono


def test_bad_color_is_rejected(tmp_path: Path):
    p = tmp_path / "brand.toml"
    p.write_text('[colors]\nbg = "black"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="bg"):
        load_brand(p)


def test_brand_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        Brand().bg = "#000000"  # type: ignore[misc]


def test_prompt_colors_lists_every_color():
    text = Brand(accent="#abcdef").prompt_colors()
    for part in ("background #0d1117", "foreground #e6edf3", "accent #abcdef", "#3fb950"):
        assert part in text
    assert "#f0883e" in text


def test_fonts_and_licenses_ship_with_the_repo():
    fonts = DEFAULT_BRAND_DIR / "fonts"
    assert (fonts / "Inter" / "OFL.txt").is_file()
    assert (fonts / "JetBrainsMono" / "OFL.txt").is_file()
    assert len(list(fonts.rglob("*.ttf"))) >= 4


def test_register_fonts_is_idempotent(monkeypatch, tmp_path: Path):
    (tmp_path / "fonts" / "A").mkdir(parents=True)
    (tmp_path / "fonts" / "A" / "a.ttf").write_bytes(b"x")
    (tmp_path / "fonts" / "b.otf").write_bytes(b"x")
    (tmp_path / "fonts" / "OFL.txt").write_text("license", encoding="utf-8")
    calls: list[str] = []

    import manimpango

    monkeypatch.setattr(manimpango, "register_font", lambda p: calls.append(p) or True)
    monkeypatch.setattr(brand_mod, "_REGISTERED", set())
    register_fonts(tmp_path)
    register_fonts(tmp_path)
    assert sorted(Path(c).name for c in calls) == ["a.ttf", "b.otf"]


def test_channel_handle_is_bscodedev():
    from bscode_studio.brand import DEFAULT_BRAND_DIR

    assert Brand().handle == "@bscodedev"
    assert load_brand(DEFAULT_BRAND_DIR / "brand.toml").handle == "@bscodedev"


# --- motion-style tokens -----------------------------------------------------

_FIXED = {"#05070a", "#8b949e", "#30363d"}


def test_brand_loads_serif_display_logo():
    b = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    assert (b.font_serif, b.font_display, b.logo) == ("Noto Serif", "Anton", "logo.png")
    assert (DEFAULT_BRAND_DIR / b.logo).is_file()


def test_old_brand_toml_without_new_keys_still_loads(tmp_path: Path):
    p = tmp_path / "brand.toml"
    p.write_text('[fonts]\nsans = "Inter"\n', encoding="utf-8")
    b = load_brand(p)
    assert (b.font_serif, b.font_display, b.logo) == ("Noto Serif", "Anton", "logo.png")


def test_tint_midpoint_and_ends():
    assert tint("#000000", "#ffffff", 0.5) == "#808080"
    assert tint("#2f81f7", "#e6edf3", 0.0) == "#2f81f7"
    assert tint("#2f81f7", "#e6edf3", 1.0) == "#e6edf3"


def test_accent_hex_maps_names_to_brand_colors():
    b = Brand()
    assert accent_hex(b, "blue") == b.accent
    assert accent_hex(b, "green") == b.accent2
    assert accent_hex(b, "orange") == b.warn
    assert accent_hex(b, "purple") == b.accent


def test_css_tokens_has_every_variable():
    css = css_tokens(Brand())
    for var in (
        "--bg",
        "--deep",
        "--fg",
        "--muted",
        "--line",
        "--surface",
        "--accent",
        "--accent-2",
        "--warn",
        "--accent-tint",
        "--sans",
        "--mono",
        "--serif",
        "--display",
    ):
        assert f"{var}:" in css, var
    assert css.lstrip().startswith(":root")


def test_css_tokens_contains_only_brand_colors():
    b = Brand()
    allowed = {b.bg, b.fg, b.accent, b.accent2, b.warn} | _FIXED
    allowed |= {tint(b.bg, b.fg, 0.06), tint(b.accent, b.fg, 0.5)}
    found = {h.lower() for h in _re.findall(r"#[0-9a-fA-F]{6}\b", css_tokens(b))}
    assert found <= {c.lower() for c in allowed}, found - allowed


def test_font_faces_point_at_bundled_files():
    css = font_faces(Brand(), "/static/fonts")
    for rel in (
        "Inter/Inter-Regular.ttf",
        "Inter/Inter-Bold.ttf",
        "JetBrainsMono/JetBrainsMonoNL-Regular.ttf",
        "JetBrainsMono/JetBrainsMonoNL-Bold.ttf",
        "NotoSerif/NotoSerif-Italic.ttf",
        "Anton/Anton-Regular.ttf",
    ):
        assert f'url("/static/fonts/{rel}")' in css
        assert (DEFAULT_BRAND_DIR / "fonts" / rel).is_file()
    assert css.count("@font-face") == 6
