import itertools
import re

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import MUTED
from bscode_studio.captions.ass import build_ass, group_words, hex_to_ass
from bscode_studio.captions.srt import beats_to_srt, fmt_ts, srt_to_vtt, words_to_srt
from bscode_studio.voice.align import BeatTiming
from bscode_studio.voice.transcribe import Word


def _words(n, step=0.4, dur=0.3, t0=0.0, texts=None):
    return [
        Word(texts[i] if texts else f"w{i}", t0 + i * step, t0 + i * step + dur, 0.9)
        for i in range(n)
    ]


def test_timestamp_formats():
    assert fmt_ts(1.25) == "00:00:01,250"
    assert fmt_ts(1.25, sep=".") == "00:00:01.250"
    assert fmt_ts(-3) == "00:00:00,000"
    assert fmt_ts(3725.0006) == "01:02:05,001"


def test_groups_fit_one_line():
    ws = _words(7, texts=["uno", "dos", "tres", "cuatro", "cinco", "seis", "siete"])
    assert [[w.text for w in g] for g in group_words(ws)] == [
        ["uno", "dos", "tres", "cuatro"],  # + "cinco" would be 25 chars
        ["cinco", "seis", "siete"],
    ]
    assert [len(g) for g in group_words(_words(7, texts=list("abcdefg")))] == [5, 2]
    long = _words(3, texts=["procesamientos", "de", "datos"])
    assert [len(g) for g in group_words(long)] == [2, 1]  # all together, 23 chars
    for g in group_words(_words(9, texts=["abcdefgh"] * 9)):
        assert len(" ".join(w.text for w in g)) <= 22


def test_breaks_on_punctuation_and_gaps():
    ws = _words(6, texts=["Mira,", "un", "mundo,", "cruel.", "Otra", "vez"])
    assert [len(g) for g in group_words(ws)] == [3, 1, 2]  # a lone "Mira," would only flash
    ws = _words(4)
    ws[2:] = [Word(w.text, w.start + 0.7, w.end + 0.7, 0.9) for w in ws[2:]]
    assert [len(g) for g in group_words(ws)] == [2, 2]


def test_srt_keeps_longer_cues():
    srt = words_to_srt(_words(12))
    assert srt.count("-->") == 3  # 5 + 5 + 2 words, as before


def test_hex_to_ass():
    assert hex_to_ass("#2f81f7") == "&H00F7812F"


def _dialogues(ass: str) -> list[str]:
    return [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]


def test_style_line_values():
    brand = Brand()
    ass = build_ass(_words(3), brand)
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    style = next(ln for ln in ass.splitlines() if ln.startswith("Style: Cap,"))
    f = style.split(",")
    assert f[1] == brand.font_sans and f[2] == "76"
    assert f[7] == "-1"  # bold
    assert (f[16], f[17], f[18]) == ("6", "2", "2")  # outline, shadow, bottom-center
    assert f[21] == "460"  # one line under the content zone (y 684..730 of 960)


def _colored(line: str) -> list[tuple[str, str]]:
    """(color, text) runs of one event."""
    return [(c, t.strip()) for c, t in re.findall(r"\{\\c&H(\w+)&\}([^{]*)", line)]


def test_the_phrase_stays_while_the_current_word_moves():
    brand = Brand()
    said, now, rest = (hex_to_ass(c)[4:] for c in (brand.fg, brand.accent, MUTED))
    lines = _dialogues(build_ass(_words(3, texts=["Una", "tabla", "grande"]), brand))
    assert [_colored(ln) for ln in lines] == [
        [(now, "Una"), (rest, "tabla grande")],
        [(said, "Una"), (now, "tabla"), (rest, "grande")],
        [(said, "Una tabla"), (now, "grande")],
    ]
    assert ["\\fad(120,0)" in ln for ln in lines] == [True, False, False]
    times = [ln.split(",")[1:3] for ln in lines]
    assert all(a[1] == b[0] for a, b in itertools.pairwise(times))  # never a blank between words


def test_emphasized_words_keep_the_accent_once_said():
    brand = Brand()
    ws = _words(3, texts=["El", "algoritmo", "va"])
    last = _dialogues(build_ass(ws, brand, emphasis={"algoritmo"}, accent=brand.warn))[-1]
    warn = hex_to_ass(brand.warn)[4:]
    assert _colored(last) == [(hex_to_ass(brand.fg)[4:], "El"), (warn, "algoritmo va")]


def test_ass_escapes():
    ws = [Word("{x}\\", 0, 0.5, 1), Word("ok", 0.5, 1.0, 1)]
    assert r"\{x\}\\" in build_ass(ws, Brand())


def test_emphasis_terms_from_storyboard():
    from importlib import resources

    from bscode_studio.captions.ass import emphasis_terms
    from bscode_studio.pipeline.services import load_storyboard

    raw = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    sb = load_storyboard(raw)
    sb.beats[1].section = "Dos punteros"
    terms = emphasis_terms(sb)
    assert "pointers" in terms and "punteros" in terms
    assert "dos" not in terms  # shorter than 4 characters


def test_overlap_and_empty_words_are_clamped():
    ws = [
        Word("a", 0.0, 1.0, 1),
        Word("", 1.0, 1.2, 1),
        Word("b", 0.5, 0.5, 1),
        Word("c", 0.9, 2.0, 1),
    ]
    srt = words_to_srt(ws)
    starts_ends = re.findall(r"(\d\d:\d\d:\d\d,\d{3}) --> (\d\d:\d\d:\d\d,\d{3})", srt)
    assert starts_ends
    prev = "00:00:00,000"
    for s, e in starts_ends:
        assert s >= prev and e >= s
        prev = e


def test_beats_to_srt_exact_bounds_and_vtt():
    timings = [BeatTiming(0.0, 2.5, 0.9), BeatTiming(2.5, 6.125, 0.9)]
    srt = beats_to_srt(["Hola", "Mundo"], timings)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,500\nHola")
    assert "2\n00:00:02,500 --> 00:00:06,125\nMundo" in srt
    vtt = srt_to_vtt(srt)
    assert vtt.startswith("WEBVTT")
    assert (
        "00:00:02.500 --> 00:00:06.125" in vtt and "," not in vtt.split("\n", 1)[1].split("Hola")[0]
    )
