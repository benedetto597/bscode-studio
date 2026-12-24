"""Small Bayesian regression over traits, made for very few Shorts.

Every effect starts at zero and moves only as far as the views allow, and all traits are fitted
together, so a publishing hour does not dress up as a theme. ``lift`` is the approximate relative
change in how much of the Short is watched per view in the feed: 0.2 means about 20 % more.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

MIN_SHOWN = 20  # feed views below this say almost nothing
MIN_SHORTS = 5
PRIOR_STAY, PRIOR_WATCH = 0.30, 0.25  # how big an effect may reasonably be, before any data
TAUS = tuple(round(0.20 + 0.05 * i, 2) for i in range(17))
FLAT = 100.0  # variance of the intercept in the marginal likelihood: practically unknown

HIGH, MEDIUM, LOW = "alta", "media", "baja"

Key = tuple[str, str]  # (trait, value)


@dataclass(frozen=True)
class Observation:
    """One published Short: what it is and what the feed did with it."""

    external_id: str
    title: str
    published_at: datetime
    traits: Mapping[str, str]
    shown: int
    stayed: int
    watched_pct: float | None
    retention: Sequence[float] | None = None
    scenes: Sequence[tuple[float, float]] = ()  # start and end second of every beat
    draft_id: str = ""


@dataclass(frozen=True)
class Forecast:
    lift: float
    probability: float  # that the lift is above zero
    level: str


NO_FORECAST = Forecast(0.0, 0.5, "")


@dataclass(frozen=True)
class Effect:
    trait: str
    value: str
    shorts: int
    lift: float
    probability: float  # that the sign is right
    level: str
    stay_rate: float
    stay_rate_others: float
    watched_pct: float | None
    watched_pct_others: float | None


@dataclass(frozen=True)
class Model:
    shorts: int = 0
    ready: bool = False
    effects: Mapping[Key, Effect] = field(default_factory=dict)
    keys: tuple[Key, ...] = ()
    constants: Mapping[str, str] = field(default_factory=dict)  # traits all Shorts share
    lifts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    covariance: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))
    prior_variance: float = 0.0

    def predict(self, traits: Mapping[str, str]) -> Forecast:
        """Forecast for a draft; a value never published only adds uncertainty."""
        if not self.ready:
            return NO_FORECAST
        known = [self.keys.index(k) for k in traits.items() if k in self.keys]
        unseen = sum(
            k not in self.keys and self.constants.get(k[0]) != k[1] for k in traits.items()
        )
        lift = float(self.lifts[known].sum())
        variance = float(self.covariance[np.ix_(known, known)].sum())
        spread = math.sqrt(variance + unseen * self.prior_variance)
        probability = _normal_cdf(lift / spread) if spread else 0.5
        weakest = min((self.effects[self.keys[j]].shorts for j in known), default=0)
        level = confidence(max(probability, 1 - probability), weakest, self.shorts)
        return Forecast(lift, probability, level)


def _normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def confidence(probability: float, shorts: int, total: int) -> str:
    """Level shown to Edgar; "" means there is nothing to say yet."""
    if probability >= 0.95 and shorts >= 6 and total >= 20:
        return HIGH
    if probability >= 0.90 and shorts >= 4:
        return MEDIUM
    if probability >= 0.70 and shorts >= 3:
        return LOW
    return ""


def _ridge(
    x: np.ndarray, y: np.ndarray, noise: np.ndarray, prior: float
) -> tuple[np.ndarray, np.ndarray]:
    """Effects and covariance with a flat intercept and N(0, prior²) on every column."""
    shared = prior**2 * x @ x.T + FLAT
    residual = y - y.mean()

    def evidence(tau: float) -> float:
        k = shared + np.diag(noise + tau**2)
        return -0.5 * (np.linalg.slogdet(k)[1] + residual @ np.linalg.solve(k, residual))

    # tau: difference between Shorts that the traits do not explain, taken from the data
    best_tau, best = TAUS[0], evidence(TAUS[0])
    for tau in TAUS[1:]:
        if (value := evidence(tau)) > best + 1e-9:
            best_tau, best = tau, value

    weight = 1 / (noise + best_tau**2)
    design = np.hstack([np.ones((len(y), 1)), x])
    precision = np.diag([0.0] + [1 / prior**2] * x.shape[1])
    covariance = np.linalg.inv(design.T @ (design * weight[:, None]) + precision)
    effects = covariance @ (design.T @ (weight * y))
    return effects[1:], covariance[1:, 1:]


def _values_by_trait(shorts: Sequence[Observation]) -> dict[str, set[str]]:
    values: dict[str, set[str]] = {}
    for short in shorts:
        for trait, value in short.traits.items():
            values.setdefault(trait, set()).add(value)
    return values


def _rates(shorts: Sequence[Observation]) -> tuple[float, float | None]:
    """Raw share that stayed, and average watched weighted by who stayed."""
    shown = sum(s.shown for s in shorts)
    watched = [(min(s.watched_pct, 100.0), s.stayed) for s in shorts if s.watched_pct and s.stayed]
    stay_rate = sum(s.stayed for s in shorts) / shown if shown else 0.0
    if not watched:
        return stay_rate, None
    return stay_rate, sum(pct * k for pct, k in watched) / sum(k for _, k in watched)


def _effect(key: Key, lift: float, sd: float, shorts: Sequence[Observation]) -> Effect:
    trait, value = key
    with_it = [s for s in shorts if s.traits.get(trait) == value]
    probability = _normal_cdf(abs(lift) / sd)
    stay, watched = _rates(with_it)
    stay_others, watched_others = _rates([s for s in shorts if s.traits.get(trait) != value])
    return Effect(
        trait=trait,
        value=value,
        shorts=len(with_it),
        lift=lift,
        probability=probability,
        level=confidence(probability, len(with_it), len(shorts)),
        stay_rate=stay,
        stay_rate_others=stay_others,
        watched_pct=watched,
        watched_pct_others=watched_others,
    )


def fit(observations: Iterable[Observation]) -> Model:
    """Learn from the Shorts with enough feed views; with fewer than five, nothing."""
    shorts = sorted(
        (o for o in observations if o.shown >= MIN_SHOWN),
        key=lambda o: (o.published_at, o.external_id),
    )
    if len(shorts) < MIN_SHORTS:
        return Model(shorts=len(shorts))
    values = _values_by_trait(shorts)
    keys = tuple((t, v) for t in sorted(values) if len(values[t]) > 1 for v in sorted(values[t]))
    constants = {t: next(iter(v)) for t, v in values.items() if len(v) == 1}
    x = np.array([[float(s.traits.get(t) == v) for t, v in keys] for s in shorts])
    x = x.reshape(len(shorts), len(keys))
    stayed = np.array([s.stayed for s in shorts], dtype=float)
    shown = np.array([s.shown for s in shorts], dtype=float)
    left = shown - stayed

    stay, stay_cov = _ridge(
        x,
        np.log((stayed + 0.5) / (left + 0.5)),
        1 / (stayed + 0.5) + 1 / (left + 0.5),
        PRIOR_STAY,
    )
    watch, watch_cov = np.zeros(len(keys)), np.eye(len(keys)) * PRIOR_WATCH**2
    timed = [i for i, s in enumerate(shorts) if s.stayed > 0 and s.watched_pct]
    if len(timed) >= MIN_SHORTS:
        # above 100 % it is a loop: it does not count more than watching it whole
        pct = np.minimum([shorts[i].watched_pct for i in timed], 100.0)
        watch, watch_cov = _ridge(x[timed], np.log(pct / 100), 1 / stayed[timed], PRIOR_WATCH)

    # turns a change in log-odds of staying into a relative change of the share that stays
    slope = 1 - stayed.sum() / shown.sum()
    lifts = slope * stay + watch
    covariance = slope**2 * stay_cov + watch_cov
    spreads = np.sqrt(np.diag(covariance))
    effects = {
        key: _effect(key, float(lifts[j]), float(spreads[j]), shorts) for j, key in enumerate(keys)
    }
    return Model(
        shorts=len(shorts),
        ready=True,
        effects=effects,
        keys=keys,
        constants=constants,
        lifts=lifts,
        covariance=covariance,
        prior_variance=slope**2 * PRIOR_STAY**2 + PRIOR_WATCH**2,
    )
