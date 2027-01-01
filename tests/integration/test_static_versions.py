"""A phone never keeps old styles: each file has an address that changes with what is in it."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
from test_art_panel import batch, make_panel, panel  # noqa: F401 - fixtures

import bscode_studio.web as web
from bscode_studio.web.common import static_url

STATIC = Path(web.__file__).parent / "static"
pytestmark = pytest.mark.render


def test_the_address_changes_only_with_the_content():
    digest = hashlib.sha256((STATIC / "app.css").read_bytes()).hexdigest()[:10]
    assert static_url("app.css") == f"/static/app.css?v={digest}"
    assert static_url("art.js") != static_url("app.js")
    with pytest.raises(FileNotFoundError):
        static_url("no-existe.css")


def test_every_page_asks_for_the_current_files(panel, batch):  # noqa: F811
    for page in ("/", "/create", "/status", "/art/marca_uno", f"/art/batches/{batch}"):
        html = panel.get(page)
        found = re.findall(r'(?:href|src)="(/static/[^"]+?\.(?:css|js))([^"]*)"', html)
        assert len(found) >= 3, page
        for path, query in found:
            name = path.removeprefix("/static/")
            assert path + query == static_url(name), (page, path)
            assert panel.http.get(path + query).status_code == 200


def test_the_browser_checks_before_it_reuses_a_file(panel):  # noqa: F811
    for path in ("/static/app.css", static_url("app.css"), static_url("app/icon.svg")):
        answer = panel.http.get(path)
        assert answer.headers["cache-control"] == "no-cache", path
        again = panel.http.get(path, headers={"If-None-Match": answer.headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"
