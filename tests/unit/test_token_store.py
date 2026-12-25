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


# --- a rejection only marks the token that was rejected (R7) ------------------------------


def test_token_id_identifies_without_revealing():
    from bscode_studio.publish.token_store import token_id

    assert token_id("page-tok") == token_id("page-tok") != token_id("page-tok-2")
    assert "page" not in token_id("page-tok") and len(token_id("page-tok")) == 16


def test_a_late_meta_rejection_does_not_touch_the_new_token(tmp_path):
    from bscode_studio.publish.meta_auth import (
        MetaToken,
        load_meta_token,
        mark_meta_revoked,
        save_meta_token,
    )
    from bscode_studio.publish.token_store import token_id

    save_meta_token(tmp_path, MetaToken("1", "BSCode", "new-tok", None, None, None))
    mark_meta_revoked(tmp_path, rejected=token_id("old-tok"))
    assert load_meta_token(tmp_path).revoked_at is None
    mark_meta_revoked(tmp_path, rejected=token_id("new-tok"))
    assert load_meta_token(tmp_path).revoked_at is not None


def test_a_late_metrics_rejection_does_not_touch_the_new_token(tmp_path):
    from bscode_studio.metrics.accounts import AccountToken, load_token, mark_revoked, save_token
    from bscode_studio.publish.token_store import token_id

    save_token(tmp_path, "bscode", AccountToken("instagram", "1", "bscode", "new-tok"))
    mark_revoked(tmp_path, "bscode", rejected=token_id("old-tok"))
    assert load_token(tmp_path, "bscode").revoked_at is None
    mark_revoked(tmp_path, "bscode", rejected=token_id("new-tok"))
    assert load_token(tmp_path, "bscode").revoked_at is not None


def test_a_late_tiktok_rejection_does_not_touch_the_new_token(tmp_path):
    from datetime import UTC, datetime

    from bscode_studio.publish.tiktok_auth import (
        TikTokToken,
        load_tiktok_token,
        mark_tiktok_revoked,
        save_tiktok_token,
    )
    from bscode_studio.publish.token_store import token_id

    when = datetime(2027, 1, 1, tzinfo=UTC)
    save_tiktok_token(tmp_path, TikTokToken("new-tok", "r", "o", "video.upload", when, None))
    mark_tiktok_revoked(tmp_path, rejected=token_id("old-tok"))
    assert load_tiktok_token(tmp_path).revoked_at is None
    mark_tiktok_revoked(tmp_path, rejected=token_id("new-tok"))
    assert load_tiktok_token(tmp_path).revoked_at is not None


def test_graph_client_says_which_token_meta_rejected():
    import httpx
    import pytest

    from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError
    from bscode_studio.publish.token_store import token_id

    def reject(_request):
        return httpx.Response(400, json={"error": {"code": 190, "message": "expired"}})

    http = httpx.Client(transport=httpx.MockTransport(reject))
    with pytest.raises(MetaAuthError) as ei:
        GraphClient("v23.0", "old-tok", http=http).get("me")
    assert ei.value.rejected == token_id("old-tok")
    assert "old-tok" not in repr(ei.value.__dict__) + str(ei.value)
