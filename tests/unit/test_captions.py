import re

from bscode_studio.brand import Brand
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


def test_grouping_sizes_and_breaks():
    assert [len(g) for g in group_words(_words(12))] == [5, 5, 2]
    ws = _words(6)
    ws[3:] = [Word(w.text, w.start + 0.6, w.end + 0.6, 0.9) for w in ws[3:]]  # 0.7 s gap
    assert [len(g) for g in group_words(ws)] == [3, 3]
    ws = _words(6, texts=["a", "b", "c.", "d", "e", "f"])
    assert [len(g) for g in group_words(ws)] == [3, 3]


def test_hex_to_ass():
    assert hex_to_ass("#2f81f7") == "&H00F7812F"


def test_ass_structure_and_karaoke_sums():
    brand = Brand()
    ws = _words(7, texts=["uno", "dos", "tres", "cuatro", "cinco", "seis", "siete"])
    ass = build_ass(ws, brand)
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    assert brand.font_sans in ass
    assert ",540,1" in ass.replace(" ", "") or "540" in ass
    dialogues = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    groups = group_words(ws)
    assert len(dialogues) == len(groups)
    for line, g in zip(dialogues, groups, strict=True):
        total = sum(int(m) for m in re.findall(r"\\k(\d+)", line))
        assert abs(total - round((g[-1].end - g[0].start) * 100)) <= 2


def test_ass_escapes_and_wraps():
    ws = [
        Word("{x}\\", 0, 0.5, 1),
        Word("anticonstitucionalmente", 0.5, 1.0, 1),
        Word("largo", 1.0, 1.5, 1),
    ]
    text = build_ass(ws, Brand())
    assert r"\{x\}\\" in text
    assert r"\N" in text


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
