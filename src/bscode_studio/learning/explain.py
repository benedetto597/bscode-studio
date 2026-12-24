"""What was learned, in words and numbers Edgar can check: page, draft and queue."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from bscode_studio.learning.brief import EXPERIMENTS, Waiting, order_waiting
from bscode_studio.learning.model import Effect, Key, Model, Observation
from bscode_studio.learning.store import Learned
from bscode_studio.learning.traits import OTHER, TOPIC_LABELS, VALUES, describe

# A new visual style or a longer hook is not a trial by itself: every new draft has them.
NOVEL_TRAITS = ("tema", "gancho", "segunda_escena", "guion")
MAX_REASONS = 3


def _published(learned: Learned) -> set[Key]:
    return {key for o in learned.observations for key in o.traits.items()}


def _phrase(key: Key) -> str:
    trait, value = key
    return f"el tema «{TOPIC_LABELS[value]}»" if trait == "tema" else describe(trait, value)


def never_published(learned: Learned, traits: Mapping[str, str]) -> list[Key]:
    done = _published(learned)
    return [
        (t, traits[t])
        for t in NOVEL_TRAITS
        if t in traits and traits[t] != OTHER and (t, traits[t]) not in done
    ]


def compare(learned: Learned, traits: Mapping[str, str]) -> list[str]:
    """How a draft looks next to what is already published."""
    if not learned.model.ready:
        return []
    effects = [e for k in traits.items() if (e := learned.model.effects.get(k)) and e.level]
    effects.sort(key=lambda e: e.probability, reverse=True)
    lines = []
    for e in effects[:MAX_REASONS]:
        side, kept = ("A favor", "mejor") if e.lift > 0 else ("En contra", "peor")
        phrase = _phrase((e.trait, e.value))
        lines.append(f"{side}: {phrase}, que retuvo {kept} (confianza {e.level}).")
    new = never_published(learned, traits)
    if new:
        lines.append(f"Nuevo en el canal: {', '.join(_phrase(k) for k in new)}.")
    return lines


# --- queue -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    id: str
    tip: str  # "" when there is nothing useful to say


def _tip(learned: Learned, traits: Mapping[str, str]) -> str:
    forecast = learned.model.predict(traits)
    trial = bool(never_published(learned, traits))
    if forecast.level and forecast.lift > 0:
        return "Se parece a lo que retuvo mejor" + (" y prueba algo nuevo" if trial else "")
    return "Prueba algo nuevo" if trial else ""


def queue(learned: Learned, drafts: Sequence[tuple[str, Mapping[str, str]]]) -> list[Place]:
    """Order in which the drafts that wait for a voice are suggested; as given if not ready."""
    if not learned.model.ready:
        return [Place(draft_id, "") for draft_id, _ in drafts]
    items = [
        Waiting(d, learned.model.predict(t).lift, bool(never_published(learned, t)))
        for d, t in drafts
    ]
    tips = {d: _tip(learned, t) for d, t in drafts}
    return [Place(draft_id, tips[draft_id]) for draft_id in order_waiting(items)]


# --- publishing hour ---------------------------------------------------------------------------


def hour_hint(model: Model) -> str:
    """A hint next to the time field. The time itself is never changed."""
    slots = [e for (trait, _), e in model.effects.items() if trait == "franja" and e.level]
    if not slots:
        return ""
    clearest = max(slots, key=lambda e: (round(e.probability, 3), e.lift > 0))
    kept = "mejor" if clearest.lift > 0 else "peor"
    when = describe("franja", clearest.value).replace("publicado", "publicados", 1)
    return (
        f"Pista: los {clearest.shorts} Shorts {when} retuvieron {kept} que el resto"
        f" (confianza {clearest.level})."
    )


# --- page --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EffectRow:
    text: str
    level: str
    detail: str


@dataclass(frozen=True)
class ShortRow:
    draft_id: str
    title: str
    stayed: int  # of every 100
    watched: int | None  # average percentage
    shown: int
    when: str


def _numbers(e: Effect) -> str:
    text = f"Se quedan {e.stay_rate * 100:.0f} de cada 100, frente a {e.stay_rate_others * 100:.0f}"
    if e.watched_pct is not None and e.watched_pct_others is not None:
        mine, others = (f"{pct:.0f}\u00a0%" for pct in (e.watched_pct, e.watched_pct_others))
        text += f"; ven el {mine} de media, frente al {others}"
    return f"{text}. {e.shorts} {'Short' if e.shorts == 1 else 'Shorts'}."


def effect_rows(model: Model, *, better: bool) -> list[EffectRow]:
    chosen = [e for e in model.effects.values() if e.level and (e.lift > 0) == better]
    chosen.sort(key=lambda e: e.probability, reverse=True)
    rows = []
    for e in chosen:
        phrase = _phrase((e.trait, e.value))
        rows.append(EffectRow(phrase[0].upper() + phrase[1:], e.level, _numbers(e)))
    return rows


def untried(learned: Learned) -> list[str]:
    """What could still be tried: scenes, hooks and lengths, then themes."""
    done = _published(learned)
    options = [*EXPERIMENTS, *(("tema", t) for t in VALUES["tema"] if t != OTHER)]
    return [_phrase(key) for key in options if key not in done]


def short_rows(learned: Learned, show_date: Callable[[datetime], str]) -> list[ShortRow]:
    """Published Shorts, first the ones whose viewers watched the most per view in the feed."""

    def score(o: Observation) -> float:
        return o.stayed / o.shown * min(o.watched_pct or 0.0, 100.0)

    return [
        ShortRow(
            draft_id=o.draft_id,
            title=o.title,
            stayed=round(100 * o.stayed / o.shown),
            watched=None if o.watched_pct is None else round(o.watched_pct),
            shown=o.shown,
            when=show_date(o.published_at),
        )
        for o in sorted(learned.observations, key=score, reverse=True)
    ]
