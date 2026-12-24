"""Qué funciona: what the studio learned from the published Shorts, with its numbers."""

from __future__ import annotations

from fastapi import APIRouter, Request

from bscode_studio.learning import explain
from bscode_studio.learning.brief import second_scene_leak
from bscode_studio.learning.model import MIN_SHORTS
from bscode_studio.web.common import fmt_local, render, svc_of, tz_of
from bscode_studio.web.learned import read_learned

router = APIRouter()


@router.get("/aprendizaje")
def learning_page(request: Request):
    svc = svc_of(request)
    with svc.session_factory() as session:
        learned = read_learned(svc, session)
    if learned is None:
        return render(request, "learning.html", nav="publications", learned=None)
    tz = tz_of(svc)
    return render(
        request,
        "learning.html",
        nav="publications",
        learned=learned,
        min_shorts=MIN_SHORTS,
        explore_pct=round(svc.settings.explore_share * 100),
        works=explain.effect_rows(learned.model, better=True),
        worse=explain.effect_rows(learned.model, better=False),
        leak=second_scene_leak(learned.observations),
        untried=explain.untried(learned),
        shorts=explain.short_rows(learned, lambda at: fmt_local(at, tz)),
    )
