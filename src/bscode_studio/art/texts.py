"""Clean hashtags and detect invented techniques, measures, or years."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

_TAG_STRIP_RE = re.compile(r"[^\w]+")
_HASHTAG_RE = re.compile(r"#([a-z0-9_]+)")
_NUM = r"\d+(?:[.,]\d+)?"
_SEP = r"(?:[ \t]*[x×][ \t]*|[ \t]+por[ \t]+)"
_UNIT = r"(?:centimetros?|milimetros?|pulgadas?|metros?|cm|mm|in|m)"
_MEASURE_RE = re.compile(
    rf"(?<![a-z0-9])"
    rf"(?:"
    rf"{_NUM}(?:(?:[ \t]*{_UNIT}\b)?{_SEP}{_NUM}){{1,2}}(?:[ \t]*{_UNIT}\b|(?![a-z0-9]))"
    rf"|{_NUM}[ \t]*{_UNIT}\b"
    rf")"
)
_NUM_RE = re.compile(_NUM)
_YEAR_RE = re.compile(r"(?<![a-z0-9])(?:19|20)\d{2}(?![a-z0-9]|[.,]\d)")
_TAG_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[!?…])(?![!?…])[ \t]*|(?<=\.)[ \t]+")
_PARAGRAPH_SPLIT_RE = re.compile(r"\n[ \t]*\n+")
_SPACES_RE = re.compile(r"[ \t]{2,}")

# (canonical label, forms matched in text, extra forms allowed in note)
_FAMILY_SPECS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("acuarela", ("acuarela", "acuarelas"), ()),
    ("óleo", ("oleo", "oleos"), ()),
    ("acrílico", ("acrilico", "acrilicos"), ()),
    ("grafito", ("grafito", "grafitos"), ()),
    ("lápiz", ("lapiz", "lapices"), ()),
    ("carboncillo", ("carboncillo", "carboncillos"), ()),
    ("tinta", ("tinta", "tintas"), ()),
    ("al pastel", ("al pastel",), ("pastel", "pasteles")),
    ("gouache", ("gouache", "gouaches"), ()),
    ("digital", ("digital", "digitales"), ()),
    ("aerosol", ("aerosol", "aerosoles"), ()),
    ("marcador", ("marcador", "marcadores"), ()),
    ("lienzo", ("lienzo", "lienzos"), ()),
    ("encargo", ("encargo", "encargos"), ()),
    ("comisión", ("comision", "comisiones"), ()),
    ("cliente", ("cliente", "clientes"), ()),
)


def _compile_family(forms: tuple[str, ...]) -> re.Pattern[str]:
    parts = [re.escape(form).replace(r"\ ", "[ \t]+") for form in forms]
    return re.compile(rf"\b(?:{'|'.join(parts)})\b")


def _tag_forms(forms: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(form.replace(" ", "") for form in forms)


_FAMILIES = tuple(
    (
        label,
        _compile_family(text_forms),
        _compile_family(text_forms + note_extra),
        _tag_forms(text_forms),
        _tag_forms(text_forms + note_extra),
    )
    for label, text_forms, note_extra in _FAMILY_SPECS
)


def clean_hashtags(tags: Sequence[str]) -> list[str]:
    """Strip non-word characters, prepend '#', and deduplicate case-insensitively."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        body = _TAG_STRIP_RE.sub("", str(raw))
        if body and body.casefold() not in seen:
            seen.add(body.casefold())
            out.append("#" + body)
    return out


def _fold_indexed(text: str) -> tuple[str, list[int]]:
    """Return lowercase accent-free text and the original index of each character."""
    chars: list[str] = []
    positions: list[int] = []
    for idx, ch in enumerate(text):
        stripped = "".join(
            c for c in unicodedata.normalize("NFD", ch) if unicodedata.category(c) != "Mn"
        ).lower()
        for out_ch in stripped:
            chars.append(out_ch)
            positions.append(idx)
    return "".join(chars), positions


def _measure_key(matched: str) -> tuple[float, ...]:
    return tuple(sorted(float(n.replace(",", ".")) for n in _NUM_RE.findall(matched)))


def _orig_slice(text: str, positions: list[int], start: int, end: int) -> str:
    orig_start = positions[start]
    orig_end = positions[end - 1] + 1
    while orig_end < len(text) and unicodedata.category(text[orig_end]) == "Mn":
        orig_end += 1
    return text[orig_start:orig_end]


def _extract_families(folded: str, *, is_note: bool) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for label, text_re, note_re, _, _ in _FAMILIES:
        pattern = note_re if is_note else text_re
        for match in pattern.finditer(folded):
            hits.append((match.start(), label))

    for tag_match in _HASHTAG_RE.finditer(folded):
        body = tag_match.group(1)
        base = tag_match.start(1)
        for label, _, _, text_tags, note_tags in _FAMILIES:
            forms = note_tags if is_note else text_tags
            for form in forms:
                if body.startswith(form):
                    hits.append((base, label))
                if body.endswith(form):
                    hits.append((base + len(body) - len(form), label))
    return hits


def _extract_measures(
    text: str, folded: str, positions: list[int]
) -> list[tuple[int, int, str, tuple[float, ...]]]:
    hits: list[tuple[int, int, str, tuple[float, ...]]] = []
    for match in _MEASURE_RE.finditer(folded):
        raw = _orig_slice(text, positions, match.start(), match.end())
        hits.append((match.start(), match.end(), raw, _measure_key(match.group(0))))
    return hits


def _extract_years(folded: str, skip_spans: Sequence[tuple[int, int]]) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for match in _YEAR_RE.finditer(folded):
        if any(start <= match.start() and match.end() <= end for start, end in skip_spans):
            continue
        hits.append((match.start(), match.group(0)))

    for tag_match in _HASHTAG_RE.finditer(folded):
        base = tag_match.start(1)
        for year_match in _TAG_YEAR_RE.finditer(tag_match.group(1)):
            hits.append((base + year_match.start(), year_match.group(0)))
    return hits


def _note_allowed(note: str) -> tuple[set[str], set[tuple[float, ...]], set[str]]:
    if not note:
        return set(), set(), set()
    folded, positions = _fold_indexed(note)
    families = {label for _, label in _extract_families(folded, is_note=True)}
    measures = _extract_measures(note, folded, positions)
    measure_keys = {key for _, _, _, key in measures}
    spans = [(start, end) for start, end, _, _ in measures]
    years = {year for _, year in _extract_years(folded, spans)}
    return families, measure_keys, years


def _invented_against(
    text: str,
    allowed: tuple[set[str], set[tuple[float, ...]], set[str]],
) -> list[str]:
    if not text:
        return []
    allowed_families, allowed_measures, allowed_years = allowed
    folded, positions = _fold_indexed(text)
    found: list[tuple[int, str]] = []

    for pos, label in _extract_families(folded, is_note=False):
        if label not in allowed_families:
            found.append((pos, label))

    measures = _extract_measures(text, folded, positions)
    for start, _, raw, key in measures:
        if key not in allowed_measures:
            found.append((start, raw))

    spans = [(start, end) for start, end, _, _ in measures]
    for pos, year in _extract_years(folded, spans):
        if year not in allowed_years:
            found.append((pos, year))

    found.sort(key=lambda item: item[0])
    out: list[str] = []
    seen: set[str] = set()
    for _, item in found:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def invented(text: str, note: str) -> list[str]:
    """Return techniques, measures, or years in ``text`` that ``note`` does not support."""
    return _invented_against(text, _note_allowed(note))


def without_invented(text: str, note: str) -> tuple[str, list[str]]:
    """Drop sentences from ``text`` that invent facts missing from ``note``."""
    allowed = _note_allowed(note)
    if not _invented_against(text, allowed):
        return text, []

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    removed: list[str] = []
    seen: set[str] = set()
    kept_paragraphs: list[str] = []

    for paragraph in _PARAGRAPH_SPLIT_RE.split(normalized):
        kept_lines: list[str] = []
        for line in paragraph.split("\n"):
            kept_sentences: list[str] = []
            for sentence in _SENTENCE_SPLIT_RE.split(line):
                piece = sentence.strip()
                if not piece:
                    continue
                bad = _invented_against(piece, allowed)
                if bad:
                    for item in bad:
                        if item not in seen:
                            seen.add(item)
                            removed.append(item)
                else:
                    kept_sentences.append(piece)
            cleaned_line = _SPACES_RE.sub(" ", " ".join(kept_sentences)).strip()
            if cleaned_line:
                kept_lines.append(cleaned_line)
        if kept_lines:
            kept_paragraphs.append("\n".join(kept_lines))

    return "\n\n".join(kept_paragraphs), removed
