"""TikTok Direct Post: creator info, post settings and the direct init payload."""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from test_tiktok_publisher import STATUS_URL, UPLOAD_URL, _ctx, _make_pub, _ok_init, _status_resp

from bscode_studio.config import Settings
from bscode_studio.domain.enums import PubStatus
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.tiktok import (
    CREATOR_INFO_URL,
    DIRECT_INIT_URL,
    INIT_URL,
    CreatorInfo,
    PostSettings,
)
from bscode_studio.publish.tiktok_auth import DIRECT_POST_SCOPES, SCOPES, scopes_for

INFO = {
    "creator_username": "bscodedev",
    "creator_nickname": "BSCode",
    "creator_avatar_url": "https://p16.example/avatar.jpg",
    "privacy_level_options": ["PUBLIC_TO_EVERYONE", "FOLLOWER_OF_CREATOR", "SELF_ONLY"],
    "comment_disabled": False,
    "duet_disabled": True,
    "stitch_disabled": False,
    "max_video_post_duration_sec": 600,
}


def _ok(data):
    return httpx.Response(200, json={"data": data, "error": {"code": "ok", "message": ""}})


@respx.mock
def test_creator_info_query():
    route = respx.post(CREATOR_INFO_URL).mock(return_value=_ok(INFO))
    pub, _ = _make_pub(direct=True)
    info = pub.creator_info()
    assert route.called
    assert info.username == "bscodedev" and info.duet_disabled
    assert info.privacy_options[0] == "PUBLIC_TO_EVERYONE"
    assert info.max_duration_sec == 600


def test_post_settings_validation():
    info = CreatorInfo.from_api(INFO)
    assert PostSettings("").validate(info) == ["Elige quién puede ver el video."]
    assert PostSettings("MUTUAL_FOLLOW_FRIENDS").validate(info)
    assert PostSettings("SELF_ONLY", brand_content=True).validate(info)
    assert PostSettings("PUBLIC_TO_EVERYONE", brand_content=True).validate(info) == []


def test_post_info_maps_toggles():
    s = PostSettings("SELF_ONLY", allow_comment=True, brand_organic=True)
    info = s.post_info("x" * 3000)
    assert len(info["title"]) == 2200
    assert info["privacy_level"] == "SELF_ONLY"
    assert info["disable_comment"] is False
    assert info["disable_duet"] is True and info["disable_stitch"] is True
    assert info["brand_organic_toggle"] is True and info["brand_content_toggle"] is False
    assert PostSettings.from_dict(s.to_dict()) == s


@respx.mock
def test_direct_submit_uses_video_init_with_post_info(tmp_path):
    direct = respx.post(DIRECT_INIT_URL).mock(return_value=_ok_init())
    inbox = respx.post(INIT_URL).mock(return_value=_ok_init())
    respx.put(UPLOAD_URL).mock(return_value=httpx.Response(201))
    respx.post(STATUS_URL).mock(return_value=_status_resp("PUBLISH_COMPLETE"))
    pub, _ = _make_pub(direct=True)
    settings = PostSettings("SELF_ONLY", allow_stitch=True).to_dict()
    res = pub.submit(_ctx(tmp_path, tiktok=settings))
    assert res.status is PubStatus.published
    assert direct.called and not inbox.called
    body = json.loads(direct.calls[0].request.content)
    assert body["post_info"]["privacy_level"] == "SELF_ONLY"
    assert body["post_info"]["disable_stitch"] is False
    assert body["post_info"]["title"] == "hola #python #dev #code"
    assert body["source_info"]["source"] == "FILE_UPLOAD"


@respx.mock
def test_direct_submit_without_settings_fails_before_upload(tmp_path):
    direct = respx.post(DIRECT_INIT_URL).mock(return_value=_ok_init())
    pub, _ = _make_pub(direct=True)
    with pytest.raises(PublishError) as exc:
        pub.submit(_ctx(tmp_path))
    assert not exc.value.retryable
    assert not direct.called


def test_scopes_follow_the_direct_post_flag():
    assert scopes_for(Settings(_env_file=None)) == SCOPES
    assert scopes_for(Settings(_env_file=None, tiktok_direct_post=True)) == DIRECT_POST_SCOPES
    assert "video.publish" in DIRECT_POST_SCOPES
