"""Static guard for LLM-authored ``custom`` Manim scenes.

This is a lint-level defence (AST allowlist), not a sandbox: the test render still runs in a
subprocess with a timeout. It returns human-readable violations so they can be fed back to
the author.
"""

from __future__ import annotations

import ast

ALLOWED_IMPORTS = frozenset({"manim", "math", "numpy", "random"})
BLOCKED_BUILTINS = frozenset(
    {
        "open",
        "exec",
        "eval",
        "compile",
        "__import__",
        # reflection / I/O helpers that would sidestep the dunder-attribute rule
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "input",
        "breakpoint",
    }
)


def _is_dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _check_build(tree: ast.Module) -> list[str]:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "build":
            a = node.args
            names = [p.arg for p in a.posonlyargs + a.args]
            if (
                len(names) != 2
                or a.vararg
                or a.kwarg
                or a.kwonlyargs
                or a.defaults
                or a.kw_defaults
            ):
                return [
                    "`build` must have exactly two positional parameters: build(scene, duration)"
                ]
            return []
    return ["missing top-level `def build(scene, duration):`"]


def check_custom_scene(code: str) -> list[str]:
    """Return violations found in ``code``; an empty list means the scene is acceptable."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"syntax error at line {exc.lineno}: {exc.msg}"]

    violations: list[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top not in ALLOWED_IMPORTS:
                    violations.append(f"line {line}: import of `{alias.name}` is not allowed")
        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module:
                violations.append(f"line {line}: relative imports are not allowed")
            elif node.module.split(".")[0] not in ALLOWED_IMPORTS:
                violations.append(f"line {line}: import from `{node.module}` is not allowed")
        elif isinstance(node, ast.Name):
            if node.id in BLOCKED_BUILTINS:
                violations.append(f"line {line}: use of `{node.id}` is not allowed")
            elif _is_dunder(node.id):
                violations.append(f"line {line}: access to `{node.id}` is not allowed")
        elif isinstance(node, ast.Attribute) and _is_dunder(node.attr):
            violations.append(f"line {line}: dunder attribute `{node.attr}` is not allowed")

    violations.extend(_check_build(tree))
    return violations
