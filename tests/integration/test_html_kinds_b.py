"""Acceptance tests for kinds group B: code_reveal, terminal, array_steps.

Protected: do not edit. Longest allowed strings; last frame must be the final state.
"""

from __future__ import annotations

import pytest
from html_kinds_support import assert_in_zone, one_beat, render_last_frame, texts

from bscode_studio.render.html.kinds import REGISTRY

pytestmark = pytest.mark.browser

CODE_18x40 = "\n".join(
    [f"total_{i:02d} = compute(values[{i:02d}], key='ab')" for i in range(17)]
    + ["return {'ok': True, 'n': len(values)} ##"]
)


def joined(boxes) -> str:
    return "".join(texts(boxes))


@pytest.mark.parametrize("kind", ["code_reveal", "terminal", "array_steps"])
def test_group_b_kinds_are_registered(kind):
    assert kind in REGISTRY


def test_code_reveal_18x40_fits():
    assert all(len(line) == 40 for line in CODE_18x40.splitlines())
    beat = one_beat(
        "code_reveal",
        {
            "language": "python",
            "code": CODE_18x40,
            "highlight_lines": [3, 18],
            "filename": "src/pipeline/compute_tot.py",
            "note": "Una sola pasada sobre values!!",
        },
        est_seconds=9,
    )
    boxes = render_last_frame(beat, duration=9)
    assert_in_zone(boxes)
    text = joined(boxes)
    assert "len(values)" in text  # last line fully typed on the last frame
    assert "compute_tot.py" in text
    assert "Una sola pasada" in text


@pytest.mark.parametrize("language", ["sql", "javascript", "java", "bash"])
def test_code_reveal_languages(language):
    code = {
        "sql": "SELECT id, name\nFROM users\nWHERE active = 1;",
        "javascript": "const add = (a, b) => a + b;\nconsole.log(add(1, 2));",
        "java": 'public class A {\n  String s = "hi";\n}',
        "bash": 'for f in *.csv; do\n  wc -l "$f"\ndone',
    }[language]
    beat = one_beat("code_reveal", {"language": language, "code": code})
    boxes = render_last_frame(beat)
    assert_in_zone(boxes)
    assert code.splitlines()[-1].strip()[:6] in joined(boxes)


def test_code_is_escaped():
    beat = one_beat("code_reveal", {"language": "javascript", "code": 'el.innerHTML = "<b>x</b>";'})
    boxes = render_last_frame(beat)
    assert not [b for b in boxes if b.tag == "b"]
    assert "<b>x</b>" in joined(boxes)


def test_terminal_10_lines_fit():
    lines = []
    for i in range(5):
        lines.append({"cmd": f"python -m etl.run --batch {i:02d} --dry-run"})
        lines.append({"out": f"✓ lote {i:02d}: 1.234 filas procesadas 0.8s"})
    assert all(len(v) <= 40 for line in lines for v in line.values())
    beat = one_beat(
        "terminal", {"title": "bash — bscode-studio/src", "lines": lines}, est_seconds=8
    )
    boxes = render_last_frame(beat, duration=8)
    assert_in_zone(boxes)
    text = joined(boxes)
    assert "lote 04" in text
    assert "bscode-studio" in text


def test_array_steps_10_values_fit():
    values = [-99999, 12345, 0, 7, 88888, -1, 42, 31415, 2718, 100000]
    ops = [
        {"op": "pointer", "i": 0, "label": "izquierda"},
        {"op": "pointer", "i": 9, "label": "derecha"},
        {"op": "highlight", "i": 4, "label": "máximo"},
        {"op": "swap", "i": 0, "j": 9, "label": "intercambio"},
        {"op": "set", "i": 5, "value": -77777, "label": "nuevo valor"},
    ]
    beat = one_beat("array_steps", {"values": values, "ops": ops}, est_seconds=7)
    boxes = render_last_frame(beat, duration=7)
    assert_in_zone(boxes)
    text = " ".join(texts(boxes))
    assert "-77777" in text.replace("−", "-").replace(".", "").replace(" ", "")
    assert "100000" in text.replace(".", "").replace(" ", "")
