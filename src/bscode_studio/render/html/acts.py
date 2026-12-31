"""What the pieces of a ``scene`` do besides showing up, linking and filling: turning into
something else, trading places, multiplying, breaking, being scanned, counting, receiving and
being orbited. ``plan_scene`` places them; this only says how each one changes on the clock."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from bscode_studio.render.html.art import RESTING_LEVEL, Fill, art_file, seconds
from bscode_studio.render.html.schedule import Timed
from bscode_studio.render.html.stage import ZONE_W, Spot
from bscode_studio.render.html.textwidth import fit_px, sans_em
from bscode_studio.storyboard.drawn import Actor, Step

MAX_COPIES = 9  # more are told by the number, not by drawing them
ORBIT_SECONDS = 2.8


def number(value: float) -> str:
    """The way the runtime writes it: 1.200 and 2,5."""
    text = f"{value:,.1f}" if value % 1 else f"{value:,.0f}"
    return text.translate(str.maketrans(",.", ".,"))


def anim(name: str, when: Timed, ease: str = "ease-out", fill: str = "both") -> str:
    return f"{name} {seconds(max(0.001, when.dur))} {ease} {seconds(when.start)} {fill}"


class Acts:
    """The changes of every actor. ``motions`` is shared with the scene: whole-drawing moves."""

    def __init__(
        self,
        uid: str,
        actors: Iterable[Actor],
        fills: dict[str, Fill],
        spots: dict[str, Spot],
        motions: dict[str, list[str]],
    ) -> None:
        self.uid = uid
        self.actors = {a.id: a for a in actors}
        self.home = dict(spots)
        self.spots = spots  # where each one is now
        self.motions = motions
        self.faces: dict[str, list[dict[str, Any]]] = {
            ref: [self._face(a.art, fills[ref])] for ref, a in self.actors.items()
        }
        self.labels: dict[str, list[dict[str, Any]]] = {
            ref: [{"text": a.label, "when": None, "gone": None}] for ref, a in self.actors.items()
        }
        self.broken: dict[str, Timed] = {}
        self.scans: dict[str, list[Timed]] = {ref: [] for ref in self.actors}
        self.numbers: dict[str, list[dict[str, Any]]] = {ref: [] for ref in self.actors}
        self.orbits: dict[str, list[dict[str, Any]]] = {ref: [] for ref in self.actors}
        self.places: dict[str, list[str]] = {ref: [] for ref in self.actors}
        self.drops: list[dict[str, Any]] = []
        self.frames: list[str] = []

    @staticmethod
    def _face(art: str, fill: Fill, when: Timed | None = None, copies: int = 1) -> dict[str, Any]:
        return {"art": art_file(art), "fill": fill, "when": when, "gone": None, "copies": copies}

    def play(self, step: Step, when: Timed, k: int) -> bool:
        """Do ``step``; False when it is not one of these."""
        act = getattr(self, f"_{step.do}", None)
        if act is None:
            return False
        act(step, when, k)
        return True

    # --- one method per action ------------------------------------------------------------

    def _morph(self, step: Step, when: Timed, k: int) -> None:
        ref = step.who[0]
        self.faces[ref][-1]["gone"] = when
        self._drop_number(ref, when)
        self.faces[ref].append(
            self._face(step.art or "", Fill(f"{self.uid}-m{k}", RESTING_LEVEL), when)
        )
        if step.text:
            self.labels[ref][-1]["gone"] = when
            self.labels[ref].append({"text": step.text, "when": when, "gone": None})

    def _swap(self, step: Step, when: Timed, k: int) -> None:
        pair = (step.who[0], step.to or "")
        before = {ref: self.spots[ref] for ref in pair}
        self.spots[pair[0]], self.spots[pair[1]] = before[pair[1]], before[pair[0]]
        for side, ref in zip((-1, 1), pair, strict=True):
            (x0, y0), (x1, y1) = (self._shift(ref, s) for s in (before[ref], self.spots[ref]))
            flat = abs(y1 - y0) < abs(x1 - x0)  # they pass each other instead of colliding
            reach = max(46, self.home[ref].size * 0.45) * side
            bow = (0, reach) if flat else (reach, 0)
            mid = ((x0 + x1) / 2 + bow[0], (y0 + y1) / 2 + bow[1])
            name = f"sw-{self.uid}-{k}{'a' if side < 0 else 'b'}"
            self.frames.append(
                f"@keyframes {name} {{ from {{ transform: translate({x0:.1f}px, {y0:.1f}px); }} "
                f"50% {{ transform: translate({mid[0]:.1f}px, {mid[1]:.1f}px); }} "
                f"to {{ transform: translate({x1:.1f}px, {y1:.1f}px); }} }}"
            )
            self.places[ref].append(anim(name, when, "ease-in-out", "forwards"))

    def _shift(self, ref: str, spot: Spot) -> tuple[float, float]:
        home = self.home[ref]
        return spot.cx - home.cx, spot.top + (spot.size - home.size) / 2 - home.top

    def _multiply(self, step: Step, when: Timed, k: int) -> None:
        ref, n = step.who[0], int(step.n or 2)
        copies = min(n, MAX_COPIES)
        now = self.faces[ref][-1]
        now["gone"] = when
        self.faces[ref].append({**now, "when": when, "gone": None, "copies": copies})
        self._drop_number(ref, when)
        self._put_number(ref, f"×{number(n)}", when)

    def _break(self, step: Step, when: Timed, k: int) -> None:
        self.broken.setdefault(step.who[0], when)

    def _scan(self, step: Step, when: Timed, k: int) -> None:
        self.scans[step.who[0]].append(when)

    def _count(self, step: Step, when: Timed, k: int) -> None:
        ref, to = step.who[0], step.n or 0.0
        before = self.numbers[ref][-1]["to"] if self.numbers[ref] else None
        self._drop_number(ref, when)
        view = self._put_number(ref, f"{number(to)} {step.text or ''}".strip(), when)
        view |= {"to": to, "from": before or 0, "unit": step.text, "decimals": int(to % 1 > 0)}

    def _drop(self, step: Step, when: Timed, k: int) -> None:
        ref = step.who[0]
        spot = self.spots[ref]
        self.drops.append(
            {
                "x": spot.cx,
                "y": spot.cy,
                "height": spot.cy + 10,  # from the top of the zone
                "art": art_file(step.art or "package"),
                "tone": self.actors[ref].tone,
                "when": when,
                "fill": Fill(f"{self.uid}-d{k}", RESTING_LEVEL),
            }
        )
        landed = Timed(when.start + when.dur * 0.72, min(0.4, when.dur * 0.5))
        self.motions[ref].append(anim("d-gulp", landed, fill="none"))

    def _orbit(self, step: Step, when: Timed, k: int) -> None:
        ref = step.who[0]
        size = self.home[ref].size
        side = max(40.0, size * 0.34)
        rx, ry, cx, cy = size * 0.56, size * 0.24, size / 2, size * 0.5
        self.orbits[ref].append(
            {
                "path": f"M{cx - rx:.1f} {cy:.1f}A{rx:.1f} {ry:.1f} 0 0 0 {cx + rx:.1f} {cy:.1f}"
                f"A{rx:.1f} {ry:.1f} 0 0 0 {cx - rx:.1f} {cy:.1f}",
                "size": side,
                "art": art_file(step.art or "satellite"),
                "when": when,
                "fill": Fill(f"{self.uid}-o{k}", RESTING_LEVEL),
                # Several go around in turn.
                "turn": f"d-orbit {seconds(ORBIT_SECONDS)} linear "
                f"{seconds(when.start - ORBIT_SECONDS * 0.35 * len(self.orbits[ref]))} infinite",
            }
        )

    # --- numbers beside a piece --------------------------------------------------------------

    def _drop_number(self, ref: str, when: Timed) -> None:
        if self.numbers[ref]:
            self.numbers[ref][-1]["gone"] = when.start

    def _put_number(self, ref: str, longest: str, when: Timed) -> dict[str, Any]:
        spot = self.spots[ref]
        size = fit_px(longest, spot.width - 30, 28, 15)
        half = (size * sans_em(longest) + 30) / 2
        inside = min(max(spot.cx, half), ZONE_W - half)
        view: dict[str, Any] = {
            "text": longest,
            "to": None,
            "size": size,
            "dx": inside - spot.cx,  # a long one at the edge moves in
            "when": when,
            "gone": None,
        }
        self.numbers[ref].append(view)
        return view

    # --- for the template --------------------------------------------------------------------

    def card(self, ref: str) -> dict[str, Any]:
        faces = [
            f
            | {
                "columns": math.ceil(math.sqrt(f["copies"])),
                "delays": [
                    (f["when"].start if f["when"] else 0)
                    + (f["when"].dur if f["when"] else 0) * 0.6 * i / f["copies"]
                    for i in range(f["copies"])
                ],
            }
            for f in self.faces[ref]
        ]
        return {
            "faces": faces,
            "labels": self.labels[ref],
            "broken": self.broken.get(ref),
            "scans": self.scans[ref],
            "numbers": self.numbers[ref],
            "orbits": self.orbits[ref],
        }
