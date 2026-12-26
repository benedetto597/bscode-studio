"""The content policy must not break any page: a real browser reports no violation."""

from __future__ import annotations

import pytest
from test_panel_behavior import browser, panel  # noqa: F401 - fixtures

from bscode_studio.web import pin as pin_mod

pytestmark = pytest.mark.browser

WATCH = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', function (e) {
  window.__csp.push(e.violatedDirective + ' ' + e.blockedURI);
});
"""


def _watched(browser):  # noqa: F811
    page = browser.new_page()
    page.add_init_script(WATCH)
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    return page, errors


def test_no_page_breaks_the_policy(panel, browser):  # noqa: F811
    base, _, drafts = panel
    page, errors = _watched(browser)
    paths = [
        "/",
        "/create",
        "/create/ai",
        "/create/idea",
        "/create/lyrics",
        "/create/art",
        "/publications",
    ]
    paths += ["/status", "/aprendizaje", "/unlock"]
    paths += [f"/drafts/{d}?paso={s}" for d in drafts for s in ("grabar", "revisar", "publicar")]
    for path in paths:
        page.goto(base + path)
        page.wait_for_load_state("networkidle")
        assert page.evaluate("window.__csp") == [], path
    assert errors == []


def test_htmx_still_works_and_a_locked_device_reads_why(panel, browser):  # noqa: F811
    base, svc, _ = panel
    pin_mod.set_pin(svc.settings.secrets_dir, "493817")
    page, errors = _watched(browser)
    page.goto(f"{base}/status")
    page.wait_for_load_state("networkidle")
    switch = page.locator('[role="switch"]').first
    switch.click()
    toast = page.locator("#toast")
    toast.get_by_role("link").wait_for()
    assert "PIN" in toast.inner_text()
    page.locator("#panel-locked a").click()
    page.locator('input[name="pin"]').fill("493817")
    page.keyboard.press("Enter")
    page.wait_for_url(f"{base}/status")
    assert page.locator("#panel-locked").count() == 0
    before = page.locator('[role="switch"]').first.get_attribute("aria-checked")
    page.locator('[role="switch"]').first.click()
    page.wait_for_function(
        "v => document.querySelector('[role=switch]').getAttribute('aria-checked') !== v",
        arg=before,
    )
    assert page.evaluate("window.__csp") == [] and errors == []
