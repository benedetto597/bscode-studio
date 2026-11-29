"""custom: run LLM-authored scene code in a restricted namespace.

Defence in depth on top of the AST guard (which is a lint, not a sandbox): the code runs with
a curated ``__builtins__`` (no open/eval/exec/compile/getattr/...), a restricted
``__import__`` that only serves filtered proxies of manim, numpy, math and random, and a
namespace without file/config helpers. The worker is also a scrubbed-env subprocess with a
timeout. Residual: ``ndarray.tofile`` and Manim's LaTeX classes are still reachable.
"""

from __future__ import annotations

import builtins as _builtins
import math
import random
from types import ModuleType

import manim
import numpy as np
from manim import Scene, config

from bscode_studio.brand import Brand
from bscode_studio.render.kinds._timing import wait_seconds
from bscode_studio.storyboard.guard import check_custom_scene

ALLOWED_MODULES = frozenset({"manim", "math", "numpy", "random"})

SAFE_BUILTINS = (
    "abs all any bool bytes callable chr complex dict divmod enumerate filter float format "
    "frozenset hasattr hash hex id int isinstance issubclass iter len list map max min next "
    "object oct ord pow print property range repr reversed round set slice sorted staticmethod "
    "classmethod str sum super tuple type zip __build_class__ "
    "Exception ArithmeticError AssertionError AttributeError IndexError KeyError "
    "NotImplementedError RuntimeError StopIteration TypeError ValueError ZeroDivisionError "
    "NotImplemented Ellipsis True False None"
).split()

# manim names that touch the filesystem, the global config or logging
MANIM_DENY = frozenset(
    {
        "guarantee_empty_existence",
        "guarantee_existence",
        "open_file",
        "ensure_executable",
        "config",
        "tempconfig",
        "logger",
        "file_ops",
    }
)
# Only these manim submodule prefixes may be imported by name; everything else is refused
# (manim.utils.commands runs subprocesses, module_ops execs files, tex_file_writing shells out).
MANIM_ALLOWED_SUBMODULES = (
    "manim.mobject",
    "manim.animation",
    "manim.constants",
    "manim.camera",
    "manim.utils.color",
    "manim.utils.rate_functions",
    "manim.utils.space_ops",
    "manim.utils.bezier",
    "manim.utils.paths",
)
NUMPY_DENY = frozenset(
    {
        "load",
        "save",
        "savez",
        "savez_compressed",
        "fromfile",
        "memmap",
        "genfromtxt",
        "loadtxt",
        "savetxt",
        "fromregex",
        "DataSource",
        "show_config",
        "info",
        "source",
    }
)
NUMPY_SUBMODULES = frozenset({"linalg", "random", "fft"})


def _proxy(
    name: str,
    source: ModuleType,
    deny: frozenset[str],
    keep_modules: frozenset[str] = frozenset(),
) -> ModuleType:
    mod = ModuleType(name)
    public: list[str] = []
    for key, value in vars(source).items():
        if key.startswith("_") or key in deny:
            continue
        if isinstance(value, ModuleType) and key not in keep_modules:
            continue
        setattr(mod, key, value)
        public.append(key)
    mod.__all__ = public
    return mod


def _build_proxies() -> dict[str, ModuleType]:
    return {
        "manim": _proxy("manim", manim, MANIM_DENY),
        "numpy": _proxy("numpy", np, NUMPY_DENY, NUMPY_SUBMODULES),
        "math": math,
        "random": random,
    }


def build_namespace(proxies: dict[str, ModuleType] | None = None) -> dict:
    """Only filtered ``manim.*``, ``math``, ``numpy as np`` and ``random`` are pre-bound."""
    proxies = proxies or _build_proxies()
    ns = {k: getattr(proxies["manim"], k) for k in proxies["manim"].__all__}
    ns.update(math=math, np=proxies["numpy"], random=random)
    return ns


def _manim_submodule_allowed(name: str) -> bool:
    return any(name == p or name.startswith(p + ".") for p in MANIM_ALLOWED_SUBMODULES)


def _make_import(proxies: dict[str, ModuleType]):
    def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
        parts = name.split(".")
        # NumPy imports its own private modules lazily from C (PyImport_ImportModule), which
        # uses this __import__ and passes fromlist=[] (a list). Python-level import statements
        # pass None or a tuple, so they never take this path.
        if name.startswith("numpy._core.") and isinstance(fromlist, list):
            return __import__(name, globals, locals, fromlist, level)
        if level != 0 or parts[0] not in ALLOWED_MODULES:
            raise ImportError(f"import of {name!r} is not allowed in custom scenes")
        top = parts[0]
        if len(parts) == 1:
            return proxies[top]
        # Submodule: only manim's, never the file/config ones; names come via a filtered proxy.
        if top != "manim" or not _manim_submodule_allowed(name):
            raise ImportError(f"import of {name!r} is not allowed in custom scenes")
        if not fromlist:
            return proxies[top]
        real = __import__(name, fromlist=["*"])
        return _proxy(name, real, MANIM_DENY)

    return restricted_import


def build_builtins(proxies: dict[str, ModuleType]) -> dict:
    safe = {n: getattr(_builtins, n) for n in SAFE_BUILTINS if hasattr(_builtins, n)}
    safe["__import__"] = _make_import(proxies)
    return safe


class _FrameCounter:
    """Counts the frames the renderer writes while a custom scene runs."""

    def __init__(self, scene: Scene) -> None:
        self.renderer = scene.renderer
        self.frames = 0
        self._orig = self.renderer.add_frame

    def __enter__(self) -> _FrameCounter:
        def counting(frame, num_frames: int = 1):
            self.frames += num_frames
            return self._orig(frame, num_frames)

        self.renderer.add_frame = counting
        return self

    def __exit__(self, *exc) -> None:
        del self.renderer.add_frame  # back to the class method


def build(scene: Scene, code: str, duration: float, brand: Brand) -> None:
    """Re-check ``code`` with the guard, exec it and call its ``build(scene, duration)``.

    The beat must end with exactly ``round(duration * fps)`` frames: fewer are padded with a
    frozen frame, more raise ValueError.
    """
    violations = check_custom_scene(code)
    if violations:
        raise ValueError("custom scene rejected by guard: " + "; ".join(violations))
    proxies = _build_proxies()
    ns = build_namespace(proxies)
    ns["__builtins__"] = build_builtins(proxies)
    ns["__name__"] = "custom_scene"
    exec(compile(code, "<custom-scene>", "exec"), ns)  # noqa: S102 (guarded above)
    fn = ns.get("build")
    if not callable(fn):
        raise ValueError("custom scene must define build(scene, duration)")
    fps = config.frame_rate
    want = round(duration * fps)
    with _FrameCounter(scene) as counter:
        fn(scene, duration)
    used = counter.frames
    if used > want:
        raise ValueError(
            f"custom scene wrote {used} frames but its beat has {want}; build() must use "
            "exactly `duration` seconds"
        )
    if used < want:  # pad with a frozen frame so the narration stays in sync
        scene.wait(wait_seconds(want - used, fps), frozen_frame=True)
