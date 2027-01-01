"""Estado: the art accounts card breathes like the others."""

from __future__ import annotations

import pytest
from test_art_panel_browser import art, phone  # noqa: F401 - fixtures
from test_panel_behavior import browser  # noqa: F401 - fixture

pytestmark = [pytest.mark.browser, pytest.mark.render]
GAP = """() => {
  const card = document.querySelector('#art-accounts');
  const box = (s) => card.querySelector(s).getBoundingClientRect();
  const list = box('.metrics-list'), button = box('a[href="/auth/art/start"]');
  const hint = [...card.querySelectorAll('.meta, .hint')].pop().getBoundingClientRect();
  return {above: button.top - list.bottom, below: hint.top - button.bottom,
          left: button.left - list.left, wide: button.width / list.width, tall: button.height};
}"""


def test_the_button_is_apart_from_the_account(art, phone):  # noqa: F811
    base, _svc = art
    for width in (360, 412):
        phone.set_viewport_size({"width": width, "height": 780})
        phone.goto(f"{base}/status")
        found = phone.evaluate(GAP)
        assert found["above"] >= 14 and found["below"] >= 10, found
        assert abs(found["left"]) <= 1 and found["wide"] >= 0.98 and found["tall"] >= 44, found
    phone.set_viewport_size({"width": 1100, "height": 800})
    found = phone.evaluate(GAP)
    assert found["above"] >= 14 and found["wide"] < 0.6, found
