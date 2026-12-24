"""The model behind the hints: small samples must stay humble."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from bscode_studio.learning.model import Observation, fit

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def obs(n, traits, shown=200, rate=0.2, watched=50.0, **kw):
    return Observation(
        external_id=f"v{n}",
        title=f"Short {n}",
        published_at=T0 + timedelta(hours=n),
        traits=traits,
        shown=shown,
        stayed=round(shown * rate),
        watched_pct=watched,
        **kw,
    )


def hooks(n_each, good=0.32, bad=0.12, shown=200, **kw):
    out = []
    for i in range(n_each):
        out.append(obs(2 * i, {"gancho": "como"}, shown, good, **kw))
        out.append(obs(2 * i + 1, {"gancho": "por_que"}, shown, bad, **kw))
    return out


def test_nothing_is_learned_from_a_handful():
    model = fit(hooks(2))
    assert not model.ready and model.shorts == 4 and model.effects == {}
    f = model.predict({"gancho": "como"})
    assert (f.lift, f.level) == (0.0, "") and f.probability == pytest.approx(0.5)
    assert fit([]).shorts == 0


def test_a_clear_and_repeated_difference_is_learned():
    model = fit(hooks(12))
    good, bad = model.effects["gancho", "como"], model.effects["gancho", "por_que"]
    assert good.lift > 0 > bad.lift
    assert good.level == bad.level == "alta" and good.probability > 0.95
    assert good.shorts == 12
    # the raw figures Edgar can check by hand
    assert good.stay_rate == pytest.approx(0.32) and good.stay_rate_others == pytest.approx(0.12)
    assert good.watched_pct == pytest.approx(50) and good.watched_pct_others == pytest.approx(50)
    assert model.predict({"gancho": "como"}).lift > 0


def test_few_shorts_never_reach_the_top_level():
    model = fit(hooks(6, good=0.45, bad=0.05, shown=400))
    assert model.effects["gancho", "como"].level == "media"


def test_few_views_move_the_needle_less():
    many, few = fit(hooks(6, shown=600)), fit(hooks(6, shown=25))
    a, b = many.effects["gancho", "como"], few.effects["gancho", "como"]
    assert 0 < b.lift < a.lift and b.probability < a.probability


def test_noise_alone_gives_no_confident_hint():
    rates = [0.18, 0.21, 0.19, 0.2, 0.22, 0.2, 0.19, 0.21, 0.2, 0.18, 0.21, 0.2]
    data = [
        obs(i, {"gancho": ("como", "por_que", "pregunta")[i % 3], "guion": "corto" if i % 2 else
                "largo"}, 100, r)
        for i, r in enumerate(rates)
    ]  # fmt: skip
    assert all(e.level in ("", "baja") for e in fit(data).effects.values())


def test_traits_that_travel_together_share_the_credit():
    """Only the hour matters here, but the theme «ia» was published mostly in the afternoon."""
    plan = [("ia", "tarde")] * 6 + [("ia", "noche")] * 3
    plan += [("algoritmos", "tarde")] * 3 + [("algoritmos", "noche")] * 6
    data = [
        obs(i, {"tema": t, "franja": f}, 300, 0.3 if f == "noche" else 0.12)
        for i, (t, f) in enumerate(plan)
    ]
    effects = fit(data).effects
    assert effects["franja", "noche"].lift > 0.1
    assert abs(effects["tema", "ia"].lift) < effects["franja", "noche"].lift / 3


def test_how_much_they_watch_counts_too():
    data = [
        obs(i, {"guion": "corto" if i % 2 else "largo"}, 300, 0.2, 85.0 if i % 2 else 35.0)
        for i in range(16)
    ]
    effects = fit(data).effects
    assert effects["guion", "corto"].lift > 0.1
    assert effects["guion", "corto"].stay_rate == pytest.approx(0.2)


def test_loops_do_not_count_more_than_a_full_watch():
    base = [obs(i, {"guion": "corto" if i % 2 else "largo"}, 300, 0.2, 100.0) for i in range(12)]
    loop = [
        obs(i, {"guion": "corto" if i % 2 else "largo"}, 300, 0.2, 340.0 if i % 2 else 100.0)
        for i in range(12)
    ]
    assert fit(loop).effects["guion", "corto"].lift == pytest.approx(
        fit(base).effects["guion", "corto"].lift
    )


def test_shorts_almost_nobody_saw_are_left_out():
    model = fit(hooks(6) + [obs(99, {"gancho": "afirmacion"}, shown=19, rate=1.0)])
    assert model.shorts == 12 and ("gancho", "afirmacion") not in model.effects


def test_zero_viewers_kept_and_unknown_watch_do_not_break():
    data = hooks(6) + [obs(98, {"gancho": "como"}, 60, 0.0, None)]
    model = fit(data)
    assert model.shorts == 13 and model.effects["gancho", "como"].lift > 0


def test_a_trait_that_never_changed_teaches_nothing():
    data = [
        obs(i, {"gancho": "como" if i % 2 else "por_que", "estilo": "cajas"}, 200, 0.2)
        for i in range(10)
    ]
    model = fit(data)
    assert not [k for k in model.effects if k[0] == "estilo"]


def test_what_was_never_tried_makes_the_forecast_less_sure():
    model = fit(hooks(12))
    known = model.predict({"gancho": "como"})
    fresh = model.predict({"gancho": "como", "segunda_escena": "terminal"})
    only_new = model.predict({"gancho": "afirmacion"})
    assert fresh.lift == pytest.approx(known.lift)
    assert 0.5 < fresh.probability < known.probability
    assert only_new.lift == 0 and only_new.level == ""


def test_the_same_data_gives_the_same_answer():
    a, b = fit(hooks(8)), fit(list(reversed(hooks(8))))
    assert a.effects["gancho", "como"].lift == pytest.approx(b.effects["gancho", "como"].lift)
