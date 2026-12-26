"""The drawn pieces (``templates/art``): their file and how full they are over time."""

from __future__ import annotations

from bscode_studio.render.html.schedule import Timed

RESTING_LEVEL = 0.65  # how full a piece looks when nobody says it
NEEDLE_SWING = 120  # degrees to each side


def seconds(value: float) -> str:
    return f"{value:.4f}s"


def art_file(name: str) -> str:
    return f"art/{name}.svg.j2"


class Fill:
    """How full one drawing is over time. Its partial asks ``cell(i, n)`` for the style of each
    part, or ``needle`` for the hand of a gauge."""

    def __init__(self, uid: str, start: float) -> None:
        self.uid = uid
        self.start = start
        self.changes: list[tuple[Timed, float]] = []

    def to(self, when: Timed, level: float) -> None:
        self.changes.append((when, level))

    def cell(self, i: int, n: int) -> str:
        on = i < round(self.start * n)
        style = f"opacity: {int(on)}"
        moves = []
        for when, level in self.changes:
            now = i < round(level * n)
            if now == on:
                continue
            # They light up one after another and go out from the last to the first.
            order = i if now else n - 1 - i
            delay = when.dur * 0.75 * order / n
            name = "art-cell-on" if now else "art-cell-off"
            dur = seconds(max(0.001, when.dur * 0.25))
            moves.append(f"{name} {dur} ease-out {seconds(when.start + delay)} forwards")
            on = now
        return style + (f"; animation: {', '.join(moves)}" if moves else "")

    @staticmethod
    def _angle(level: float) -> str:
        return f"rotate({(level * 2 - 1) * NEEDLE_SWING:.1f}deg)"

    @property
    def needle(self) -> str:
        style = (
            "transform-box: view-box; transform-origin: 60px 62px; "
            f"transform: {self._angle(self.start)}"
        )
        moves = [
            f"nd-{self.uid}-{k} {seconds(max(0.001, when.dur))} var(--spring) "
            f"{seconds(when.start)} forwards"
            for k, (when, _) in enumerate(self.changes)
        ]
        return style + (f"; animation: {', '.join(moves)}" if moves else "")

    def keyframes(self) -> str:
        out, before = [], self.start
        for k, (_, level) in enumerate(self.changes):
            out.append(
                f"@keyframes nd-{self.uid}-{k} {{ from {{ transform: {self._angle(before)}; }} "
                f"to {{ transform: {self._angle(level)}; }} }}"
            )
            before = level
        return "\n".join(out)


def resting(name: str | None) -> dict[str, object] | None:
    """What a template needs to draw a piece that only decorates, or None."""
    return {"name": art_file(name), "fill": Fill("rest", RESTING_LEVEL)} if name else None
