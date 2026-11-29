from __future__ import annotations

import pytest

from bscode_studio.storyboard.guard import check_custom_scene

GOOD = (
    "from manim import *\n"
    "import numpy as np\n"
    "def build(scene, duration):\n"
    '    scene.play(Write(Text("hi")), run_time=duration)\n'
)


def test_accepts_valid_scene():
    assert check_custom_scene(GOOD) == []


def test_accepts_submodule_import():
    code = "import manim.utils.color\nimport math, random\ndef build(scene, duration):\n    pass\n"
    assert check_custom_scene(code) == []


def _with_build(body: str) -> str:
    return body + "\ndef build(scene, duration):\n    pass\n"


@pytest.mark.parametrize(
    "code",
    [
        _with_build("import os"),
        _with_build("from subprocess import run"),
        _with_build("from os.path import join"),
        _with_build("from . import x"),
        _with_build('open("x")'),
        _with_build('eval("1")'),
        _with_build('exec("1")'),
        _with_build('compile("1", "f", "exec")'),
        _with_build('__import__("os")'),
        _with_build("().__class__.__bases__"),
        _with_build("x = __builtins__"),
        _with_build('getattr(scene, "__class__")'),
        "x = 1\n",
        "def build(scene):\n    pass\n",
        "def build(scene, duration, extra):\n    pass\n",
        "def build(*args):\n    pass\n",
        "class A:\n    def build(scene, duration):\n        pass\n",
        "def build(scene, duration:\n",
    ],
)
def test_rejects_violations(code):
    violations = check_custom_scene(code)
    assert violations
    assert all(isinstance(v, str) and v for v in violations)


def test_syntax_error_is_reported_not_raised():
    violations = check_custom_scene("def build(scene, duration:\n")
    assert len(violations) == 1
    assert "syntax" in violations[0].lower()
