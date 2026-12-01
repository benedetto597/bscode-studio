from __future__ import annotations

import json

import pytest

from bscode_studio.publish import token_store
from bscode_studio.publish.token_store import load_json, save_json_atomic


def test_save_and_load_roundtrip(tmp_path):
    p = tmp_path / "t.json"
    save_json_atomic(p, {"a": 1})
    assert load_json(p) == {"a": 1}


def test_save_json_atomic_keeps_old_file_on_failure(tmp_path, monkeypatch):
    p = tmp_path / "t.json"
    save_json_atomic(p, {"old": True})

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(token_store.json, "dumps", boom)
    with pytest.raises(RuntimeError):
        save_json_atomic(p, {"new": True})
    assert json.loads(p.read_text(encoding="utf-8")) == {"old": True}
    assert [f.name for f in tmp_path.iterdir()] == ["t.json"]


def test_load_json_missing_or_corrupt_returns_none(tmp_path):
    assert load_json(tmp_path / "missing.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load_json(bad) is None
    lst = tmp_path / "list.json"
    lst.write_text("[1]", encoding="utf-8")
    assert load_json(lst) is None
