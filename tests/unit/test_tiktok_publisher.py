from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr

from bscode_studio.config import Settings
from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError
from bscode_studio.publish.tiktok import (
    INBOX_WARNING,
    INIT_URL,
    MAX_CHUNK_SIZE,
    MAX_FINAL_CHUNK_SIZE,
    MB,
    MIN_CHUNK_SIZE,
    STATUS_URL,
    TikTokAuthError,
    TikTokInboxPublisher,
    plan_chunks,
)
from bscode_studio.publish.tiktok_auth import (
    TOKEN_URL,
    TikTokToken,
    ensure_valid_tiktok_token,
    save_tiktok_token,
)

UPLOAD_URL = "https://open-upload.tiktokapis.com/video/?upload_id=fake-upload-1"
PUBLISH_ID = "v_inbox_file~v2.fake123"
ACCESS_TOK = "fake-tt-access-token"
REFRESH_TOK = "fake-tt-refresh-token"
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _quiet_http_loggers():
    names = ("httpx", "httpcore")
    old = {n: logging.getLogger(n).level for n in names}
    for n in names:
        logging.getLogger(n).setLevel(logging.WARNING)
    yield
    for n, lvl in old.items():
        logging.getLogger(n).setLevel(lvl)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


def _token(access: str = ACCESS_TOK, refresh: str = REFRESH_TOK) -> TikTokToken:
    return TikTokToken(
        access_token=access,
        refresh_token=refresh,
        open_id="fake-open-id",
        scope="user.info.basic,video.upload",
        expires_at=NOW + timedelta(hours=2),
        refresh_expires_at=NOW + timedelta(days=365),
    )


def _ctx(tmp_path: Path, data: bytes = b"0123456789", **kw) -> PublishContext:
    video = tmp_path / "video.mp4"
    video.write_bytes(data)
    return PublishContext(
        draft_id="d1",
        video=video,
        thumbnail=None,
        captions={},
        youtube=None,
        caption_text="hola #python #dev #code",
        scheduled_at=NOW,
        synthetic=False,
        **kw,
    )


def _make_pub(provider=None, **kw):
    clock = FakeClock()
    tok = _token()
    prov = provider or (lambda force, stale: tok)
    pub = TikTokInboxPublisher(prov, sleep=clock.sleep, clock=clock.now, **kw)
    return pub, clock


def _ok_init():
    return httpx.Response(
        200,
        json={
            "data": {"publish_id": PUBLISH_ID, "upload_url": UPLOAD_URL},
            "error": {"code": "ok", "message": "", "log_id": "log1"},
        },
    )


def _status_resp(status: str, fail_reason: str = "", **extra):
    return httpx.Response(
        200,
        json={
            "data": {"status": status, "fail_reason": fail_reason, **extra},
            "error": {"code": "ok", "message": "", "log_id": "log2"},
        },
    )


# --- attributes & protocol ---------------------------------------------------


def test_publisher_attributes_and_can_resume():
    pub, _ = _make_pub()
    assert pub.platform is Platform.tiktok
    assert pub.mode == "api"
    assert pub.native_schedule is False
    assert pub.can_resume(f"ttp:{PUBLISH_ID}") is True
    assert pub.can_resume(PUBLISH_ID) is False
    assert pub.can_resume("fbv:123") is False


# --- chunk math (<5MB, 30MB, 150MB) ------------------------------------------


def test_plan_chunks_under_5mb_single_chunk():
    size = 3 * MB + 123
    chunk_size, ranges = plan_chunks(size)
    assert chunk_size == size
    assert ranges == [(0, size - 1)]


def test_plan_chunks_30mb():
    size = 30 * MB
    chunk_size, ranges = plan_chunks(size)
    assert MIN_CHUNK_SIZE <= chunk_size <= MAX_CHUNK_SIZE
    assert len(ranges) == size // chunk_size
    assert ranges[0][0] == 0 and ranges[-1][1] == size - 1
    assert ranges == [(0, size - 1)]


def test_plan_chunks_100mb_splits_into_two_valid_chunks():
    size = 100 * MB
    chunk_size, ranges = plan_chunks(size)
    assert MIN_CHUNK_SIZE <= chunk_size <= MAX_CHUNK_SIZE
    assert len(ranges) == 2
    assert ranges == [(0, 50 * MB - 1), (50 * MB, 100 * MB - 1)]


def test_plan_chunks_150mb_final_chunk_absorbs_remainder_up_to_128mb():
    size = 150 * MB
    chunk_size, ranges = plan_chunks(size)
    assert MIN_CHUNK_SIZE <= chunk_size <= MAX_CHUNK_SIZE
    assert chunk_size == 64 * MB
    assert len(ranges) == 2
    assert ranges == [(0, 64 * MB - 1), (64 * MB, 150 * MB - 1)]
    first_len = ranges[0][1] - ranges[0][0] + 1
    final_len = ranges[1][1] - ranges[1][0] + 1
    assert first_len == 64 * MB
    assert final_len == 86 * MB <= MAX_FINAL_CHUNK_SIZE
    assert first_len + final_len == size


def test_plan_chunks_empty_file_fails():
    with pytest.raises(PublishError) as exc:
        plan_chunks(0)
    assert exc.value.retryable is False


# --- happy submit, Content-Range headers, checkpoint before first PUT --------


@respx.mock
def test_submit_multi_chunk_headers_and_checkpoint_before_first_put(tmp_path):
    events: list[str] = []
    payload = b"abcdefghijklmnopqrstuvwxyz"  # 26 bytes; max_chunk_size=10 -> 10 + 16

    init_route = respx.post(INIT_URL).mock(return_value=_ok_init())

    def handle_put(request: httpx.Request) -> httpx.Response:
        events.append(f"put:{request.headers['content-range']}")
        return httpx.Response(206 if len(events) == 2 else 201)

    put_route = respx.put(UPLOAD_URL).mock(side_effect=handle_put)
    status_route = respx.post(STATUS_URL).mock(
        side_effect=[
            _status_resp("PROCESSING_UPLOAD"),
            _status_resp("SEND_TO_USER_INBOX"),
        ]
    )

    pub, clock = _make_pub(max_chunk_size=10, poll_interval=5)

    def checkpoint(ext_id: str) -> None:
        events.append(f"checkpoint:{ext_id}")
        assert put_route.call_count == 0  # checkpoint MUST happen before the first PUT

    res = pub.submit(_ctx(tmp_path, data=payload, checkpoint=checkpoint))

    assert res.status is PubStatus.manual
    assert res.external_id == f"ttp:{PUBLISH_ID}"
    assert INBOX_WARNING in res.warnings
    assert clock.sleeps == [5]

    # Verify init JSON body & Bearer auth
    assert init_route.call_count == 1
    init_req = init_route.calls[0].request
    assert init_req.headers["authorization"] == f"Bearer {ACCESS_TOK}"
    assert json.loads(init_req.content) == {
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": 26,
            "chunk_size": 10,
            "total_chunk_count": 2,
        }
    }

    # Verify ordering: checkpoint before first PUT, then exact Content-Range/Length/Type
    assert events == [
        f"checkpoint:ttp:{PUBLISH_ID}",
        "put:bytes 0-9/26",
        "put:bytes 10-25/26",
    ]
    assert put_route.call_count == 2
    req0, req1 = (c.request for c in put_route.calls)
    assert req0.headers["content-type"] == "video/mp4"
    assert req0.headers["content-length"] == "10"
    assert req0.headers["content-range"] == "bytes 0-9/26"
    assert req0.content == payload[:10]
    assert "authorization" not in req0.headers

    assert req1.headers["content-type"] == "video/mp4"
    assert req1.headers["content-length"] == "16"
    assert req1.headers["content-range"] == "bytes 10-25/26"
    assert req1.content == payload[10:]
    assert "authorization" not in req1.headers

    assert status_route.call_count == 2
    assert json.loads(status_route.calls[0].request.content) == {"publish_id": PUBLISH_ID}


@respx.mock
def test_checkpoint_failure_aborts_before_any_put(tmp_path):
    respx.post(INIT_URL).mock(return_value=_ok_init())
    put_route = respx.put(UPLOAD_URL).mock(return_value=httpx.Response(201))
    pub, _ = _make_pub()

    def boom(_ext_id: str) -> None:
        raise RuntimeError("claim lost")

    with pytest.raises(RuntimeError, match="claim lost"):
        pub.submit(_ctx(tmp_path, checkpoint=boom))
    assert put_route.call_count == 0


# --- resume never calls init -------------------------------------------------


@respx.mock
def test_resume_never_calls_init_or_put(tmp_path):
    init_route = respx.post(INIT_URL).mock(return_value=_ok_init())
    put_route = respx.put(UPLOAD_URL).mock(return_value=httpx.Response(201))
    status_route = respx.post(STATUS_URL).mock(return_value=_status_resp("SEND_TO_USER_INBOX"))
    pub, _ = _make_pub()
    res = pub.submit(_ctx(tmp_path, resume_id=f"ttp:{PUBLISH_ID}"))
    assert res.status is PubStatus.manual
    assert res.external_id == f"ttp:{PUBLISH_ID}"
    assert INBOX_WARNING in res.warnings
    assert init_route.call_count == 0
    assert put_route.call_count == 0
    assert status_route.call_count == 1
    assert json.loads(status_route.calls[0].request.content) == {"publish_id": PUBLISH_ID}


# --- status mapping in check() and submit() ----------------------------------


@respx.mock
@pytest.mark.parametrize("raw_status", ["PROCESSING_UPLOAD", "PROCESSING_DOWNLOAD"])
def test_check_processing_maps_to_publishing(raw_status):
    respx.post(STATUS_URL).mock(return_value=_status_resp(raw_status))
    pub, _ = _make_pub()
    res = pub.check(f"ttp:{PUBLISH_ID}")
    assert res.status is PubStatus.publishing
    assert res.external_id == f"ttp:{PUBLISH_ID}"


@respx.mock
def test_check_send_to_user_inbox_maps_to_manual_with_warning():
    respx.post(STATUS_URL).mock(return_value=_status_resp("SEND_TO_USER_INBOX"))
    pub, _ = _make_pub()
    res = pub.check(f"ttp:{PUBLISH_ID}")
    assert res.status is PubStatus.manual
    assert res.external_id == f"ttp:{PUBLISH_ID}"
    assert res.warnings == [INBOX_WARNING]


@respx.mock
def test_check_publish_complete_maps_to_published():
    respx.post(STATUS_URL).mock(return_value=_status_resp("PUBLISH_COMPLETE"))
    pub, _ = _make_pub()
    res = pub.check(f"ttp:{PUBLISH_ID}")
    assert res.status is PubStatus.published
    assert res.external_id == PUBLISH_ID


@respx.mock
def test_check_publish_complete_keeps_the_live_post_id():
    respx.post(STATUS_URL).mock(
        return_value=_status_resp("PUBLISH_COMPLETE", publicaly_available_post_id=[7400001])
    )
    pub, _ = _make_pub()
    res = pub.check(f"ttp:{PUBLISH_ID}")
    assert res.status is PubStatus.published
    assert res.external_id == "7400001"


@respx.mock
def test_check_and_submit_failed_include_fail_reason(tmp_path):
    respx.post(STATUS_URL).mock(
        return_value=_status_resp("FAILED", fail_reason="frame_rate_check_failed")
    )
    pub, _ = _make_pub()
    res = pub.check(f"ttp:{PUBLISH_ID}")
    assert res.status is PubStatus.failed
    assert any("frame_rate_check_failed" in w for w in res.warnings)

    with pytest.raises(PublishError, match="frame_rate_check_failed") as exc:
        pub.submit(_ctx(tmp_path, resume_id=f"ttp:{PUBLISH_ID}"))
    assert exc.value.retryable is False
    assert exc.value.clear_resume is True


@respx.mock
def test_submit_processing_timeout_is_retryable_and_keeps_resume_id(tmp_path):
    respx.post(STATUS_URL).mock(return_value=_status_resp("PROCESSING_UPLOAD"))
    pub, clock = _make_pub(poll_interval=5, poll_timeout=12)
    with pytest.raises(PublishError, match="timeout") as exc:
        pub.submit(_ctx(tmp_path, resume_id=f"ttp:{PUBLISH_ID}"))
    assert exc.value.retryable is True
    assert exc.value.clear_resume is False
    assert sum(clock.sleeps) <= 12


# --- error mapping: 429, 5xx, network, TikTok codes, 401 refresh-then-fail ---


@respx.mock
@pytest.mark.parametrize("http_status", [429, 500, 503])
def test_http_429_and_5xx_are_retryable(tmp_path, http_status):
    respx.post(INIT_URL).mock(return_value=httpx.Response(http_status, text="try later"))
    pub, _ = _make_pub()
    with pytest.raises(PublishError) as exc:
        pub.submit(_ctx(tmp_path))
    assert exc.value.retryable is True
    assert exc.value.http_status == http_status


@respx.mock
def test_network_error_on_init_and_put_are_retryable(tmp_path):
    respx.post(INIT_URL).mock(side_effect=httpx.ConnectError(f"boom {ACCESS_TOK}"))
    pub, _ = _make_pub()
    with pytest.raises(PublishError) as exc:
        pub.submit(_ctx(tmp_path))
    assert exc.value.retryable is True
    assert ACCESS_TOK not in str(exc.value)

    respx.post(INIT_URL).mock(return_value=_ok_init())
    respx.put(UPLOAD_URL).mock(side_effect=httpx.ReadTimeout(f"timeout {UPLOAD_URL}"))
    with pytest.raises(PublishError) as exc2:
        pub.submit(_ctx(tmp_path))
    assert exc2.value.retryable is True
    assert "upload_id" not in str(exc2.value)


@respx.mock
@pytest.mark.parametrize(
    ("code", "snippet"),
    [
        ("scope_not_authorized", "permisos"),
        ("spam_risk_too_many_pending_share", "pendientes"),
        ("invalid_param", "parámetros"),
    ],
)
def test_tiktok_non_retryable_error_codes_give_spanish_messages(tmp_path, code, snippet):
    respx.post(INIT_URL).mock(
        return_value=httpx.Response(
            400, json={"error": {"code": code, "message": "raw detail", "log_id": "x"}}
        )
    )
    pub, _ = _make_pub()
    with pytest.raises(PublishError, match=snippet) as exc:
        pub.submit(_ctx(tmp_path))
    assert exc.value.retryable is False


@respx.mock
def test_401_triggers_one_refresh_then_fails_when_still_401(tmp_path):
    settings = Settings(
        _env_file=None,
        secrets_dir=tmp_path / "secrets",
        tiktok_client_key="fake-key",
        tiktok_client_secret=SecretStr("fake-secret"),
        tiktok_redirect_uri="https://example.ts.net/auth/tiktok/callback",
    )
    save_tiktok_token(settings.secrets_dir, _token())

    init_route = respx.post(INIT_URL).mock(
        return_value=httpx.Response(
            401,
            json={"error": {"code": "access_token_invalid", "message": "expired", "log_id": "1"}},
        )
    )
    refresh_route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "open_id": "fake-open-id",
                "scope": "user.info.basic,video.upload",
                "access_token": "fake-refreshed-access",
                "expires_in": 86400,
                "refresh_token": "fake-rotated-refresh",
                "refresh_expires_in": 31536000,
            },
        )
    )

    pub = TikTokInboxPublisher(
        lambda force, stale: ensure_valid_tiktok_token(
            settings, force_refresh=force, stale_access_token=stale, now=NOW
        )
    )
    with pytest.raises(TikTokAuthError) as exc:
        pub.submit(_ctx(tmp_path))
    assert exc.value.retryable is False
    assert refresh_route.call_count == 1
    assert init_route.call_count == 2
    assert init_route.calls[0].request.headers["authorization"] == f"Bearer {ACCESS_TOK}"
    assert init_route.calls[1].request.headers["authorization"] == "Bearer fake-refreshed-access"


@respx.mock
def test_401_triggers_one_refresh_and_succeeds_if_new_token_works(tmp_path):
    settings = Settings(
        _env_file=None,
        secrets_dir=tmp_path / "secrets",
        tiktok_client_key="fake-key",
        tiktok_client_secret=SecretStr("fake-secret"),
        tiktok_redirect_uri="https://example.ts.net/auth/tiktok/callback",
    )
    save_tiktok_token(settings.secrets_dir, _token())

    init_route = respx.post(INIT_URL).mock(
        side_effect=[
            httpx.Response(
                401,
                json={"error": {"code": "access_token_invalid", "message": "expired"}},
            ),
            _ok_init(),
        ]
    )
    refresh_route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "open_id": "fake-open-id",
                "scope": "user.info.basic,video.upload",
                "access_token": "fake-refreshed-ok",
                "expires_in": 86400,
                "refresh_token": "fake-rotated-refresh",
                "refresh_expires_in": 31536000,
            },
        )
    )
    respx.put(UPLOAD_URL).mock(return_value=httpx.Response(201))
    respx.post(STATUS_URL).mock(return_value=_status_resp("SEND_TO_USER_INBOX"))

    pub = TikTokInboxPublisher(
        lambda force, stale: ensure_valid_tiktok_token(
            settings, force_refresh=force, stale_access_token=stale, now=NOW
        )
    )
    res = pub.submit(_ctx(tmp_path))
    assert res.status is PubStatus.manual
    assert refresh_route.call_count == 1
    assert init_route.call_count == 2
    assert init_route.calls[1].request.headers["authorization"] == "Bearer fake-refreshed-ok"
