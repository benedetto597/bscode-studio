"""Lyrics line: LRC parsing, fragment choice, code validation, style rotation, timing."""

from __future__ import annotations

import html as html_mod
import re

import httpx
import pytest
import respx

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import css_tokens
from bscode_studio.lyrics.code import CodeLine, LyricsCode, next_style
from bscode_studio.lyrics.fragment import TAIL_SECONDS, clock, parse_clock, pick_fragment
from bscode_studio.lyrics.source import LRCLIB, LyricLine, LyricsError, fetch_synced, parse_lrc
from bscode_studio.render.lyrics import type_schedule

LRC = """\
[00:01.00] intro line
[00:05.50] verse one
[00:10.00][00:30.00] chorus hook
[00:14.00][00:34.00] chorus two
[00:18.00] verse two
[00:22.25]
[00:38.00] outro
"""


def test_parse_lrc_repeats_multi_tags_and_skips_blanks():
    lines = parse_lrc(LRC)
    assert [ln.t for ln in lines] == [1.0, 5.5, 10.0, 14.0, 18.0, 30.0, 34.0, 38.0]
    assert lines[2].text == "chorus hook" and lines[5].text == "chorus hook"


def test_parse_lrc_rejects_untimed_text():
    with pytest.raises(LyricsError):
        parse_lrc("just words\nno tags")


def test_pick_fragment_defaults_to_first_chorus():
    frag = pick_fragment(parse_lrc(LRC), song_end=40.0)
    assert frag.start == 10.0
    assert frag.lines[0] == LyricLine(0.0, "chorus hook")
    assert 8.0 <= frag.duration <= 21.2
    assert all(ln.t < frag.duration for ln in frag.lines)


def test_pick_fragment_explicit_window():
    frag = pick_fragment(parse_lrc(LRC), start=5.0, end=19.0)
    assert (frag.start, frag.end) == (5.0, 19.0 + TAIL_SECONDS)  # sung until 19, then the tail
    assert [ln.text for ln in frag.lines] == ["verse one", "chorus hook", "chorus two", "verse two"]
    assert frag.lines[0].t == 0.5


def test_pick_fragment_rejects_too_long_or_empty_windows():
    lines = parse_lrc(LRC)
    with pytest.raises(LyricsError):
        pick_fragment(lines, start=0.0, end=60.0)
    with pytest.raises(LyricsError):
        pick_fragment(lines, start=100.0)


def test_clock_round_trip():
    assert parse_clock("0:47") == 47.0
    assert parse_clock("1:02.5") == 62.5
    assert parse_clock("47") == 47.0
    assert parse_clock("") is None
    assert clock(62.4) == "1:02"


def _code(*lines: tuple[int, str], language: str = "sql") -> LyricsCode:
    return LyricsCode(
        language=language,
        filename="song.sql",
        lines=[CodeLine(lyric=i, code=c) for i, c in lines],
    )


def test_code_limits_line_length_and_order():
    with pytest.raises(ValueError, match="max 34"):
        _code((0, "x" * 35))
    with pytest.raises(ValueError, match="backwards"):
        _code((1, "a"), (0, "b"))


def test_code_must_cover_every_lyric_and_match_style():
    code = _code((0, "SELECT 1;"), (2, "-- end"))
    with pytest.raises(ValueError, match="missing indexes \\[1\\]"):
        code.check_against(3, "sql")
    with pytest.raises(ValueError, match="needs language javascript"):
        _code((0, "a")).check_against(1, "editor")
    _code((0, "a"), (1, "b")).check_against(2, "sql")


def test_style_rotates_sql_then_editor():
    assert [next_style(n) for n in range(4)] == ["sql", "editor", "sql", "editor"]


def test_type_schedule_follows_lyric_times_and_splits_slots():
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    code = _code((0, "SELECT hook"), (0, "FROM chorus"), (1, "WHERE two"), (2, "-- verse"))
    sched = type_schedule(code, frag)
    assert sched[0][0] == 0.0
    assert 0.0 < sched[1][0] < 4.0  # second line of the same lyric starts mid-slot
    assert sched[2][0] == 4.0 and sched[3][0] == 8.0
    assert all(s < e for s, e in sched)


def _doc(code: LyricsCode, frag, style: str, language: str = "es") -> str:
    from bscode_studio.render.html.lyrics_doc import build_lyrics_document

    return build_lyrics_document(
        code,
        frag,
        style,
        artist="Bulin 47",
        title="Dame Hombro",
        language=language,
        handle="@bscode.dev",
        brand=Brand(),
        fps=30,
    )


def _text(doc: str) -> str:
    return html_mod.unescape(re.sub(r"<[^>]+>", "", doc))


def test_tail_is_1_8():
    assert TAIL_SECONDS == 1.8


def test_lyrics_document_keeps_every_code_char():
    code = _code((0, "SELECT a, 'b'"), (0, "FROM t; -- x"))
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    lines = re.findall(
        r'<[^>]*\bdata-start="[^"]*"[^>]*>(.*?)</div>', _doc(code, frag, "sql"), re.S
    )
    assert [_text(line).strip() for line in lines] == ["SELECT a, 'b'", "FROM t; -- x"]


def test_lyrics_document_lines_follow_type_schedule():
    code = _code((0, "SELECT hook"), (0, "FROM chorus"), (1, "WHERE two"), (2, "-- verse"))
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    doc = _doc(code, frag, "sql")
    starts = [float(v) for v in re.findall(r'data-start="([0-9.]+)"', doc)]
    ends = [float(v) for v in re.findall(r'data-end="([0-9.]+)"', doc)]
    sched = type_schedule(code, frag)
    assert starts == [round(s, 3) for s, _ in sched]
    assert ends == [round(e, 3) for _, e in sched]


def test_lyrics_document_uses_brand_colors_only():
    code = _code((0, "SELECT a, 'b', 42"), (0, "FROM t; -- x"))
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    doc = _doc(code, frag, "sql")
    allowed = {h.lower() for h in re.findall(r"#[0-9a-fA-F]{6}\b", css_tokens(Brand()))}
    found = {h.lower() for h in re.findall(r"#[0-9a-fA-F]{3,8}\b", doc)}
    assert found <= allowed, found - allowed
    for catppuccin in ("cba6f7", "f5c2e7", "11111b", "1e1e2e"):
        assert catppuccin not in doc.lower()


@pytest.mark.parametrize(
    ("style", "language", "chip"),
    [
        ("sql", "sql", "✓ query OK"),
        ("sql", "python", "✓ ok"),
        ("editor", "javascript", "✓ 0 errors"),
    ],
)
def test_lyrics_document_status_chip_per_language(style, language, chip):
    code = _code((0, "x = 1" if language != "sql" else "SELECT 1"), language=language)
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    text = _text(_doc(code, frag, style))
    assert chip in text
    others = {"✓ query OK", "✓ ok", "✓ 0 errors"} - {chip}
    assert not any(o in text for o in others)


@pytest.mark.parametrize(
    ("language", "label"), [("sql", "query console"), ("python", "python console")]
)
def test_data_style_console_label_matches_the_language(language, label):
    code = _code((0, "x = 1" if language != "sql" else "SELECT 1"), language=language)
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    doc = _doc(code, frag, "sql")
    assert re.findall(r'class="ly-console-label">([^<]*)<', doc) == [label]


def test_lyrics_document_shows_hook_credit_and_handle():
    code = _code((0, "SELECT 1"))
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    text = _text(_doc(code, frag, "sql"))
    assert "«Dame Hombro»" in text and "pero la letra es SQL" in text
    assert "Bulin 47" in text and "@bscode.dev" in text and "song.sql" in text
    en = _text(_doc(code, frag, "sql", language="en"))
    assert "but the lyrics are SQL" in en


def test_lyrics_document_escapes_code_and_titles():
    code = _code((0, 'x = "<script>alert(1)</script>"'), language="python")
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    from bscode_studio.render.html.lyrics_doc import build_lyrics_document

    doc = build_lyrics_document(
        code,
        frag,
        "sql",
        artist="<b>A</b>",
        title="<i>T</i>",
        language="es",
        handle="@bscode.dev",
        brand=Brand(),
        fps=30,
    )
    assert "<script>alert" not in doc and "<b>A</b>" not in doc and "<i>T</i>" not in doc


@respx.mock
def test_fetch_synced_falls_back_to_search():
    respx.get(f"{LRCLIB}/get").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{LRCLIB}/search").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"trackName": "Plain", "artistName": "A", "syncedLyrics": None},
                {"trackName": "Song", "artistName": "Band‏", "syncedLyrics": "[00:01.00] hi"},
            ],
        )
    )
    track = fetch_synced("Band", "Song")
    assert (track.artist, track.title, track.lines) == ("Band", "Song", [LyricLine(1.0, "hi")])


@respx.mock
def test_fetch_synced_raises_when_nothing_synced():
    respx.get(f"{LRCLIB}/get").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{LRCLIB}/search").mock(return_value=httpx.Response(200, json=[]))
    with pytest.raises(LyricsError):
        fetch_synced("Nobody", "Nothing")


def test_type_schedule_leaves_the_tail_for_the_status_chip():
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=19.0)  # last lyric sung 18-19 s
    last = len(frag.lines) - 1
    long = "RETURN " + "x" * 27  # 34 chars, the max
    code = _code((0, "SELECT hook"), (last, long), (last, long))
    sched = type_schedule(code, frag)
    assert max(e for _, e in sched) <= frag.duration - TAIL_SECONDS + 1e-6


def test_status_chip_pops_before_the_video_ends():
    # Last lyric starts inside the tail: the 0.4 s minimum slot overruns it, the chip must not.
    frag = pick_fragment(parse_lrc(LRC), start=10.0, end=20.0)
    last = len(frag.lines) - 1
    code = _code((0, "SELECT hook"), (last, "RETURN a_long_line_here"), (last, "RETURN b"))
    doc = _doc(code, frag, "sql")
    chip_at = float(re.search(r'ly-status-chip"[^>]*?([0-9.]+)s both', doc).group(1))
    assert chip_at <= frag.duration - 0.5


@pytest.mark.parametrize("bad", ["a\rb", "a\u2028b", "a\u2029b", "a\x00b", "a\x1bb"])
def test_lyrics_code_lines_refuse_control_and_line_separators(bad):
    from pydantic import ValidationError

    from bscode_studio.lyrics.code import LyricsCode

    with pytest.raises(ValidationError):
        LyricsCode(language="python", filename="song.py", lines=[{"lyric": 0, "code": bad}])
