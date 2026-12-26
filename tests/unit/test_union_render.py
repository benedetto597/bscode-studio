"""Unit tests for Union style Task 3: array_steps, kinds B/C, sparkles, lyrics, icons, prompt."""

from __future__ import annotations

import re
from importlib import resources

from bscode_studio.brand import Brand
from bscode_studio.lyrics.code import CodeLine, LyricsCode
from bscode_studio.lyrics.fragment import pick_fragment
from bscode_studio.lyrics.source import parse_lrc
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.kinds_b import plan_array_steps
from bscode_studio.render.html.lyrics_doc import build_lyrics_document
from bscode_studio.storyboard.schema import ICONS, Beat, Storyboard


def _static_css(rel: str) -> str:
    return (
        resources.files("bscode_studio.render.html")
        .joinpath("static", *rel.split("/"))
        .read_text(encoding="utf-8")
    )


def _css_rule(css: str, selector: str) -> str:
    pattern = re.compile(re.escape(selector) + r"\s*\{([^}]*)\}", re.S)
    match = pattern.search(css)
    assert match is not None, f"missing CSS rule for {selector!r}"
    return match.group(1)


def _array_beat(
    *,
    title: str | None = None,
    tagline: str | None = None,
    ops: list[dict] | None = None,
) -> Beat:
    params: dict = {
        "values": [5, 2, 8, 1],
        "ops": ops
        or [
            {"op": "highlight", "i": 0, "j": 1, "label": "compara"},
            {"op": "swap", "i": 0, "j": 1},
            {"op": "pointer", "i": 3, "label": "ordenado"},
        ],
    }
    if title is not None:
        params["title"] = title
    if tagline is not None:
        params["tagline"] = tagline
    return Beat.model_validate(
        {
            "id": "b1",
            "kind": "array_steps",
            "params": params,
            "narration_es": "Compara vecinos y los cambia.",
            "narration_en": "Compares neighbors and swaps them.",
            "on_screen_text": "Compara vecinos",
            "est_seconds": 4.0,
        }
    )


def _render_single_beat(beat: Beat) -> str:
    sb = Storyboard.model_construct(beats=[beat], accent="blue")
    return build_document(sb, [beat.est_seconds], Brand(), fps=30)


def test_array_steps_heading_renders_only_when_given():
    with_both = _array_beat(title="Compara vecinos", tagline="y los cambia")
    ctx_both = plan_array_steps(with_both, 0.0, 4.0, 30)
    assert ctx_both["title"] == "Compara vecinos"
    assert ctx_both["tagline"] == "y los cambia"
    assert ctx_both["step_heading"] is not None
    html_both = _render_single_beat(with_both)
    assert 'class="as-title"' in html_both
    assert 'class="as-tagline"' in html_both
    assert "Compara vecinos" in html_both
    assert "y los cambia" in html_both
    assert "card card-focus" in html_both

    title_only = _array_beat(title="Compara vecinos")
    ctx_title = plan_array_steps(title_only, 0.0, 4.0, 30)
    assert ctx_title["step_heading"] is not None
    html_title = _render_single_beat(title_only)
    assert 'class="as-title"' in html_title
    assert 'class="as-tagline"' not in html_title

    without = _array_beat()
    ctx_without = plan_array_steps(without, 0.0, 4.0, 30)
    assert ctx_without["title"] is None
    assert ctx_without["tagline"] is None
    assert ctx_without["step_heading"] is None
    html_without = _render_single_beat(without)
    assert 'class="as-title"' not in html_without
    assert 'class="as-tagline"' not in html_without


def test_array_steps_compare_is_orange_and_pointer_green():
    css = _static_css("kinds/kinds_b.css")
    compare_rule = _css_rule(css, ".b-cell-compare")
    assert "var(--warn)" in compare_rule
    assert "2px" in compare_rule

    pointer_ring_rule = _css_rule(css, ".b-cell-pointer")
    pointer_chip_rule = _css_rule(css, ".b-ptr-chip")
    assert "var(--ok)" in pointer_ring_rule
    assert "var(--ok)" in pointer_chip_rule

    beat = _array_beat()
    html = _render_single_beat(beat)
    assert "b-cell-compare" in html
    assert "b-cell-pointer" in html
    assert "b-ptr-chip" in html
    # Swap moves left cell over (-24px apex) and right cell under (+24px apex).
    assert "-24.0px" in html
    assert "24.0px" in html


def test_array_steps_pointer_label_rendered_once_no_status_banner():
    beat = Beat.model_validate(
        {
            "id": "b1",
            "kind": "array_steps",
            "params": {
                "values": [5, 3, 8, 1, 2],
                "title": "Compara vecinos",
                "tagline": "y empuja el mayor",
                "ops": [
                    {"op": "highlight", "i": 3, "j": 4, "label": "compara"},
                    {"op": "swap", "i": 3, "j": 4},
                    {"op": "pointer", "i": 4, "label": "mayor"},
                ],
            },
            "narration_es": "Compara vecinos y marca el mayor.",
            "narration_en": "Compares neighbors and marks the largest.",
            "on_screen_text": "Compara vecinos",
            "est_seconds": 5.0,
        }
    )
    html = _render_single_beat(beat)
    assert "b-op-banner" not in html
    assert "b-arr-banners" not in html
    assert html.count(">mayor<") == 1
    assert 'class="b-ptr-chip"' in html


def test_array_steps_compares_clear_when_pointer_or_next_op_starts():
    beat = Beat.model_validate(
        {
            "id": "b1",
            "kind": "array_steps",
            "params": {
                "values": [5, 3, 8, 1, 2],
                "title": "Ordena",
                "tagline": "paso a paso",
                "ops": [
                    {"op": "highlight", "i": 0, "j": 1, "label": "compara"},
                    {"op": "swap", "i": 0, "j": 1},
                    {"op": "highlight", "i": 3, "j": 4},
                    {"op": "swap", "i": 3, "j": 4},
                    {"op": "pointer", "i": 4, "label": "mayor"},
                ],
            },
            "narration_es": "Compara pares y marca el mayor al final.",
            "narration_en": "Compares pairs and marks the largest at the end.",
            "on_screen_text": "Paso a paso",
            "est_seconds": 6.0,
        }
    )
    ctx = plan_array_steps(beat, 0.0, 6.0, 30)
    # steps[0] is heading; ops start at steps[1].
    op_steps = ctx["steps"][1:]
    first_swap_start = op_steps[1].start
    second_hl_start = op_steps[2].start
    pointer_start = op_steps[4].start

    all_compares = [comp for cell in ctx["cells"] for comp in cell["compares"]]
    assert len(all_compares) == 4  # 2 cells from first highlight + 2 cells from second highlight

    # First pair kept its compare ring across its own swap, then cleared at the next highlight.
    first_pair = [c for c in all_compares if c["start"] == op_steps[0].start]
    assert len(first_pair) == 2
    for comp in first_pair:
        assert comp["hide_at"] is not None
        assert comp["hide_at"] > first_swap_start
        assert comp["hide_at"] == second_hl_start

    # Once the pointer step starts, NO compare ring remains active on ANY cell
    # (including the non-pointer cell from the last compared pair).
    for cell in ctx["cells"]:
        for comp in cell["compares"]:
            assert comp["hide_at"] is not None
            assert comp["hide_at"] <= pointer_start
            assert "b-caret-off" in comp["anim"]

    # Highlight badges also clear before the pointer step.
    for hb in ctx["highlight_badges"]:
        assert hb["hide_at"] is not None
        assert hb["hide_at"] <= pointer_start

    # Only the pointer target stays active at the end.
    assert len(ctx["pointers"]) == 1
    assert ctx["pointers"][0]["hide_at"] is None
    assert ctx["pointers"][0]["label"] == "mayor"

    # A swap of a different pair or a set op also clears an active compare ring.
    other_ops_beat = _array_beat(
        ops=[
            {"op": "highlight", "i": 0, "j": 1},
            {"op": "swap", "i": 2, "j": 3},
            {"op": "highlight", "i": 0, "j": 1},
            {"op": "set", "i": 2, "value": 99},
        ]
    )
    other_ctx = plan_array_steps(other_ops_beat, 0.0, 4.0, 30)
    hl0_start = other_ctx["steps"][0].start
    swap_start = other_ctx["steps"][1].start
    hl2_start = other_ctx["steps"][2].start
    set_start = other_ctx["steps"][3].start
    other_compares = [comp for cell in other_ctx["cells"] for comp in cell["compares"]]
    assert len(other_compares) == 4
    first_hl = [comp for comp in other_compares if comp["start"] == hl0_start]
    second_hl = [comp for comp in other_compares if comp["start"] == hl2_start]
    assert len(first_hl) == 2
    assert len(second_hl) == 2
    for comp in first_hl:
        assert comp["hide_at"] == swap_start
    for comp in second_hl:
        assert comp["hide_at"] == set_start


def test_no_sparkles():
    raw = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    sb = load_storyboard(raw)
    short_html = build_document(sb, [2.0, 3.0, 3.0, 3.0, 2.0], Brand(), fps=30)
    assert 'class="sparkle' not in short_html
    assert "sparkles" not in short_html

    lrc = "[00:10.00] linea uno\n[00:14.00] linea dos\n[00:18.00] linea tres\n"
    frag = pick_fragment(parse_lrc(lrc), start=10.0, end=19.0)
    code = LyricsCode(
        language="sql",
        filename="song.sql",
        lines=[CodeLine(lyric=0, code="SELECT 1;"), CodeLine(lyric=1, code="FROM song;")],
    )
    lyrics_html = build_lyrics_document(
        code,
        frag,
        "sql",
        artist="Artista",
        title="Cancion",
        language="es",
        handle="@bscode.dev",
        brand=Brand(),
        fps=30,
    )
    assert 'class="sparkle' not in lyrics_html
    assert "sparkles" not in lyrics_html


def test_animations_are_born_paused():
    """A playing transform animation is ticked on the compositor thread and frame 0 could
    show it; every document must pause all animations until window.__seek moves them."""
    import re

    paused = re.compile(
        r"\*,\s*\*::before,\s*\*::after\s*\{\s*animation-play-state:\s*paused\s*!important;\s*\}"
    )
    raw = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    short_html = build_document(load_storyboard(raw), [2.0, 3.0, 3.0, 3.0, 2.0], Brand(), fps=30)
    assert paused.search(short_html)

    lrc = "[00:10.00] linea uno\n[00:14.00] linea dos\n[00:18.00] linea tres\n"
    lyrics_html = build_lyrics_document(
        LyricsCode(
            language="sql",
            filename="song.sql",
            lines=[CodeLine(lyric=0, code="SELECT 1;"), CodeLine(lyric=1, code="FROM t;")],
        ),
        pick_fragment(parse_lrc(lrc), start=10.0, end=19.0),
        "sql",
        artist="Artista",
        title="Cancion",
        language="es",
        handle="@bscode.dev",
        brand=Brand(),
        fps=30,
    )
    assert paused.search(lyrics_html)


def test_lyrics_subtitle_is_orange_serif():
    css = _static_css("lyrics.css")
    sub_rule = _css_rule(css, ".ly-subtitle")
    assert "var(--serif)" in sub_rule
    assert "italic" in sub_rule
    assert "var(--warn)" in sub_rule

    win_rule = _css_rule(css, ".ly-window")
    assert "rgba(var(--accent-rgb), 0.55)" in win_rule
    assert "0 0 30px rgba(var(--accent-rgb), 0.2)" in win_rule


def test_icons_help_circle_and_list():
    icons_dir = resources.files("bscode_studio.render.html").joinpath("templates", "icons")
    for name in ("help-circle", "list"):
        assert name in ICONS
        svg_file = icons_dir.joinpath(f"{name}.svg")
        assert svg_file.is_file(), f"missing icon {name}.svg"
        content = svg_file.read_text(encoding="utf-8").strip()
        assert content.startswith('<svg viewBox="0 0 24 24" aria-hidden="true">')
        assert content.endswith("</svg>")


def test_prompt_requires_sub_icon_and_sections():
    prompt = (
        resources.files("bscode_studio.authoring")
        .joinpath("prompts", "storyboard.md")
        .read_text(encoding="utf-8")
    )
    lower = prompt.lower()
    # title_card closing phrase
    assert "26" in prompt
    assert "light blue serif" in lower
    assert "repeat" in lower
    # concept_flow objects, sub, icon, new icons, highlight bounds
    assert "`sub`" in prompt and "`icon`" in prompt
    assert "help-circle" in prompt and "list" in prompt
    assert "at most 2" in lower
    # array_steps title & tagline
    assert "title:" in prompt and "tagline:" in prompt
    assert "22" in prompt and "24" in prompt
    # sections required
    assert "2-4 sections" in lower
    assert "required" in lower
