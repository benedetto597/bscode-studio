"""From the model to a decision: follow or try, what to ask the author, what to tell Edgar."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from bscode_studio.learning.model import (
    HIGH,
    LOW,
    MEDIUM,
    MIN_SHORTS,
    Effect,
    Key,
    Model,
    Observation,
)
from bscode_studio.learning.traits import TOPIC_LABELS, describe, describe_en
from bscode_studio.storyboard.patterns import PATTERNS

EXPLOIT, EXPLORE, ASKED = "explotar", "explorar", "pedido"
MAX_BONUS, BONUS_PER_LIFT = 12.0, 40.0  # radar points
MAX_HINTS = 4
WORRYING_LEAK = 0.25
TRIAL_EVERY = 3

# What the author can decide. The theme comes with the idea and the hour is Edgar's.
AUTHOR_TRAITS = ("gancho", "largo_gancho", "segunda_escena", "guion", "patron")
# What is decided after the script, when the style is automatic.
STYLE_TRAITS = ("acabado", "clip")
# In order of preference when several were tried equally little.
EXPERIMENTS: tuple[Key, ...] = (
    *(
        ("segunda_escena", kind)
        for kind in (
            "scene",
            "chart",
            "versus",
            "timeline",
            "anatomy",
            "layers",
            "zoom",
            "cycle",
            "code_reveal",
            "array_steps",
            "terminal",
            "compare",
            "stat",
            "keyword",
            "concept_flow",
        )
    ),
    *(("patron", name) for name in PATTERNS),
    *(("gancho", kind) for kind in ("afirmacion", "pregunta", "por_que", "como")),
    *(("guion", size) for size in ("corto", "medio", "largo")),
)
CONFIDENCE_EN = {HIGH: "high", MEDIUM: "medium", LOW: "low"}


def next_role(recent: Sequence[str], share: float) -> str:
    """Role of the next draft so that at least ``share`` of them try something new."""
    decided = [r for r in recent if r != ASKED]
    due = math.floor((len(decided) + 1) * share + 0.05)  # so that 0.33 means one in three
    return EXPLORE if decided.count(EXPLORE) < due else EXPLOIT


def topic_bonus(model: Model, topic: str) -> float:
    """Points added to the radar score: enough to break near ties, not to replace the radar."""
    effect = model.effects.get(("tema", topic))
    if effect is None or not effect.level:
        return 0.0
    return max(-MAX_BONUS, min(MAX_BONUS, effect.lift * BONUS_PER_LIFT))


def choose_experiment(tried: Mapping[Key, int]) -> Key:
    return min(EXPERIMENTS, key=lambda key: tried.get(key, 0))


# --- where people leave ------------------------------------------------------------------------


@dataclass(frozen=True)
class Leak:
    """Of the viewers who were there when the second scene began, how many left during it."""

    shorts: int
    lost: float
    seconds: float


def _at(curve: Sequence[float], second: float, duration: float) -> float:
    index = round(second / duration * len(curve)) - 1
    return curve[max(0, min(index, len(curve) - 1))]


def second_scene_leak(observations: Sequence[Observation]) -> Leak | None:
    total = lost = seconds = 0.0
    shorts = 0
    for o in observations:
        if not o.retention or len(o.scenes) < 2 or o.stayed <= 0:
            continue
        duration = o.scenes[-1][1]
        start, end = o.scenes[1]
        before = _at(o.retention, start, duration) if duration > 0 else 0.0
        if before <= 0:
            continue
        shorts += 1
        total += o.stayed
        lost += o.stayed * max(0.0, 1 - _at(o.retention, end, duration) / before)
        seconds += o.stayed * (end - start)
    if shorts < MIN_SHORTS:
        return None
    return Leak(shorts, lost / total, seconds / total)


# --- the brief ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Brief:
    role: str
    topic: str
    experiment: Key | None
    guidance: str  # English, for the script author; "" when there is nothing to say
    reasons: list[str]  # Spanish, for Edgar
    shorts: int
    hints: list[str] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        """Content of the ``learning`` event."""
        return {
            "role": self.role,
            "topic": self.topic,
            "experiment": list(self.experiment) if self.experiment else None,
            "reasons": self.reasons,
            "hints": self.hints,
            "guidance": self.guidance,
            "shorts": self.shorts,
        }


def _usable_hints(model: Model, experiment: Key | None) -> list[Effect]:
    tested = {experiment[0]} if experiment else set()
    if "gancho" in tested:
        tested.add("largo_gancho")
    usable = [
        e
        for e in model.effects.values()
        if e.level and e.trait in AUTHOR_TRAITS and e.trait not in tested
    ]
    return sorted(usable, key=lambda e: e.probability, reverse=True)[:MAX_HINTS]


def _guidance(model: Model, hints: Sequence[Effect], leak: Leak | None, test: Key | None) -> str:
    lines: list[str] = []
    for e in hints:
        what, sure = describe_en(e.trait, e.value), f"({CONFIDENCE_EN[e.level]} confidence)"
        lines.append(
            f"- Prefer {what} {sure}."
            if e.lift > 0
            else f"- Avoid {what} unless the topic needs it {sure}."
        )
    if leak:
        lines.append(
            f"- On average {leak.lost:.0%} of the viewers who stayed left during the second scene"
            f" (about {leak.seconds:.0f} s). Keep the second scene under 5 seconds and show"
            " something concrete in it."
        )
    if lines:
        lines.insert(
            0,
            f"Hints from the channel's {model.shorts} published Shorts. They are weak evidence,"
            " not rules: Edgar's note and the storyboard rules always win.",
        )
    if test:
        lines.append(
            f"This draft tests something new: use {describe_en(*test)}."
            " Follow it unless it makes the explanation worse."
        )
    return "\n".join(lines)


def _topic_reason(model: Model, topic: str) -> str:
    name = f"El tema «{TOPIC_LABELS.get(topic, topic)}»"
    effect = model.effects.get(("tema", topic))
    if effect is None:
        return f"{name} todavía no tiene resultados con los que comparar."
    if not effect.level:
        return f"{name} todavía no muestra una diferencia clara."
    better = "mejor" if effect.lift > 0 else "peor"
    return f"{name} retuvo {better} que los demás (confianza {effect.level})."


def _reasons(
    model: Model, topic: str, hints: Sequence[Effect], leak: Leak | None, test: Key | None
) -> list[str]:
    if model.ready:
        out = [f"Se basa en los resultados de {model.shorts} Shorts publicados."]
        out.append(_topic_reason(model, topic))
    else:
        out = [
            "Todavía no hay suficientes Shorts con resultados para aprender"
            f" ({model.shorts} de {MIN_SHORTS})."
        ]
    if test:
        out.append(
            f"Es una prueba: {describe(*test)}. Se ha usado poco, y sin probar no se aprende."
        )
    for e in hints:
        asked, kept = ("Se pidió", "mejor") if e.lift > 0 else ("Se evitó", "peor")
        phrase = describe(e.trait, e.value)
        out.append(f"{asked}: {phrase}, que retuvo {kept} (confianza {e.level}).")
    if leak:
        out.append(
            f"De cada 100 personas que se quedaban, {leak.lost * 100:.0f} se fueron en la segunda"
            " escena: se pidió más corta y concreta."
        )
    return out


def make_brief(
    model: Model,
    observations: Sequence[Observation],
    topic: str,
    role: str,
    experiment: Key | None = None,
) -> Brief:
    """What the author is asked for in this draft, and why."""
    hints = _usable_hints(model, experiment)
    leak = second_scene_leak(observations) if model.ready else None
    if leak and leak.lost <= WORRYING_LEAK:
        leak = None
    return Brief(
        role=role,
        topic=topic,
        experiment=experiment,
        guidance=_guidance(model, hints, leak, experiment),
        reasons=_reasons(model, topic, hints, leak, experiment),
        shorts=model.shorts,
        hints=[describe(e.trait, e.value) for e in hints],
    )


# --- order of the drafts that wait for a voice ---------------------------------------------------


@dataclass(frozen=True)
class Waiting:
    id: str
    lift: float
    trial: bool  # has something that was never published


def order_waiting(items: Sequence[Waiting]) -> list[str]:
    """Best forecast first, and every third place for a draft that tries something new."""
    left = sorted(items, key=lambda w: w.lift, reverse=True)
    out: list[str] = []
    while left:
        wants_trial = (len(out) + 1) % TRIAL_EVERY == 0
        pick = next((w for w in left if w.trial == wants_trial), left[0])
        left.remove(pick)
        out.append(pick.id)
    return out
