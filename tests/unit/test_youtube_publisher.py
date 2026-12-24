import json
import os
import socket
import ssl
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httplib2
import pytest
from googleapiclient.errors import HttpError

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.metadata.build import YouTubeMeta
from bscode_studio.publish.base import PublishContext, PublishError
from bscode_studio.publish.youtube import QUOTA, YouTubePublisher
from bscode_studio.publish.youtube_auth import AuthMissing, _save_token, load_youtube_service

FUTURE = datetime(2030, 11, 25, tzinfo=UTC)


def http_error(status: int, reason: str = "x") -> HttpError:
    body = json.dumps({"error": {"errors": [{"reason": reason}]}}).encode()
    return HttpError(SimpleNamespace(status=status, reason=reason), body)


def make_ctx(tmp_path: Path, scheduled_at=FUTURE, synthetic=True, thumb=True) -> PublishContext:
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    es = tmp_path / "es.srt"
    en = tmp_path / "en.srt"
    es.write_text("1")
    en.write_text("1")
    t = tmp_path / "t.png"
    t.write_bytes(b"x")
    return PublishContext(
        draft_id="d1",
        video=v,
        thumbnail=t if thumb else None,
        captions={"es": es, "en": en},
        youtube=YouTubeMeta("Titulo", "Desc ES", "Title", "Desc EN", ["a", "b"]),
        caption_text=None,
        scheduled_at=scheduled_at,
        synthetic=synthetic,
    )


def make_service(list_status=None, chunks=None):
    svc = MagicMock()
    req = svc.videos.return_value.insert.return_value
    req.next_chunk.side_effect = chunks or [(None, {"id": "vid123"})]
    status = (
        list_status
        if list_status is not None
        else {"privacyStatus": "private", "publishAt": "2030-11-25T00:00:00Z"}
    )
    svc.videos.return_value.list.return_value.execute.return_value = {"items": [{"status": status}]}
    return svc


def publisher(svc, sleeps=None):
    sleep = sleeps.append if sleeps is not None else (lambda s: None)
    return YouTubePublisher(lambda: svc, sleep=sleep)


@pytest.fixture(autouse=True)
def mfu():
    with patch("bscode_studio.publish.youtube.MediaFileUpload") as m:
        yield m


def test_insert_body_and_quota(tmp_path, mfu):
    svc = make_service()
    res = publisher(svc).submit(make_ctx(tmp_path))
    kw = svc.videos.return_value.insert.call_args.kwargs
    assert kw["part"] == "snippet,status,localizations"
    body = kw["body"]
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["publishAt"] == "2030-11-25T00:00:00Z"
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert body["status"]["containsSyntheticMedia"] is True
    assert body["snippet"]["categoryId"] == "27"
    assert body["snippet"]["defaultLanguage"] == "es"
    assert body["snippet"]["defaultAudioLanguage"] == "es"
    assert body["localizations"]["en"] == {"title": "Title", "description": "Desc EN"}
    assert mfu.call_args_list[0].kwargs["resumable"] is True
    assert mfu.call_args_list[0].kwargs["mimetype"] == "video/mp4"
    caps = svc.captions.return_value.insert.call_args_list
    got = [
        (c.kwargs["body"]["snippet"]["language"], c.kwargs["body"]["snippet"]["name"]) for c in caps
    ]
    assert got == [("es", "Español"), ("en", "English")]
    assert caps[0].kwargs["body"]["snippet"]["videoId"] == "vid123"
    assert caps[0].kwargs["body"]["snippet"]["isDraft"] is False
    assert res.status is PubStatus.scheduled and not res.locked_private
    assert res.external_id == "vid123" and "vid123" in res.url
    assert res.quota_units == 1600 + 800 + 50 + 1
    assert QUOTA["videos.insert"] == 1600
    assert res.warnings == []


def test_publish_at_converted_to_utc(tmp_path):
    svc = make_service()
    tz = timezone(timedelta(hours=-6))
    ctx = make_ctx(tmp_path, scheduled_at=datetime(2030, 11, 24, 18, 0, tzinfo=tz))
    publisher(svc).submit(ctx)
    body = svc.videos.return_value.insert.call_args.kwargs["body"]
    assert body["status"]["publishAt"] == "2030-11-25T00:00:00Z"


def test_naive_scheduled_at_rejected(tmp_path):
    ctx = make_ctx(tmp_path, scheduled_at=datetime(2030, 11, 25))
    with pytest.raises(PublishError) as e:
        publisher(make_service()).submit(ctx)
    assert not e.value.retryable


def test_too_soon_is_refused_without_uploading(tmp_path):
    svc = make_service()
    for delta in (timedelta(minutes=5), timedelta(minutes=-30)):
        with pytest.raises(PublishError) as e:
            publisher(svc).submit(make_ctx(tmp_path, scheduled_at=datetime.now(UTC) + delta))
        assert not e.value.retryable and "too close" in str(e.value)
    svc.videos.return_value.insert.assert_not_called()


def test_locked_private_when_no_publish_at_after_upload(tmp_path):
    svc = make_service(list_status={"privacyStatus": "private"})
    res = publisher(svc).submit(make_ctx(tmp_path))
    assert res.locked_private is True and res.status is PubStatus.scheduled


def test_thumbnail_error_is_warning(tmp_path):
    svc = make_service()
    svc.thumbnails.return_value.set.return_value.execute.side_effect = http_error(403, "forbidden")
    res = publisher(svc).submit(make_ctx(tmp_path))
    assert res.status is PubStatus.scheduled
    assert any("thumbnail" in w.lower() for w in res.warnings)


def test_caption_failure_is_warning_not_failure(tmp_path):
    svc = make_service()
    svc.captions.return_value.insert.return_value.execute.side_effect = http_error(400, "bad")
    res = publisher(svc).submit(make_ctx(tmp_path))
    assert res.status is PubStatus.scheduled
    assert len([w for w in res.warnings if "caption" in w.lower()]) == 2


def test_retries_transient_then_succeeds(tmp_path):
    svc = make_service(chunks=[http_error(503), ConnectionError("x"), (None, {"id": "vid123"})])
    sleeps: list[float] = []
    res = publisher(svc, sleeps).submit(make_ctx(tmp_path))
    assert res.external_id == "vid123"
    assert sleeps == [1, 2]


def test_gives_up_after_five_retries_retryable(tmp_path):
    svc = make_service(chunks=[http_error(500)] * 6)
    with pytest.raises(PublishError) as e:
        publisher(svc, []).submit(make_ctx(tmp_path))
    assert e.value.retryable is True
    assert svc.videos.return_value.insert.return_value.next_chunk.call_count == 6


def test_progress_chunks_loop(tmp_path):
    chunks = [(SimpleNamespace(), None), (SimpleNamespace(), None), (None, {"id": "v9"})]
    svc = make_service(chunks=chunks)
    assert publisher(svc).submit(make_ctx(tmp_path)).external_id == "v9"


def test_quota_exceeded_non_retryable(tmp_path):
    svc = make_service(chunks=[http_error(403, "quotaExceeded")])
    with pytest.raises(PublishError) as e:
        publisher(svc).submit(make_ctx(tmp_path))
    assert e.value.retryable is False and "quota" in str(e.value).lower()


def test_other_http_error_non_retryable(tmp_path):
    svc = make_service(chunks=[http_error(400, "invalidTitle")])
    with pytest.raises(PublishError) as e:
        publisher(svc).submit(make_ctx(tmp_path))
    assert e.value.retryable is False


def test_check_states():
    def check(items):
        svc = MagicMock()
        svc.videos.return_value.list.return_value.execute.return_value = {"items": items}
        return publisher(svc).check("v1")

    assert check([{"status": {"privacyStatus": "public"}}]).status is PubStatus.published
    r = check([{"status": {"privacyStatus": "private", "publishAt": "2030-11-25T00:00:00Z"}}])
    assert r.status is PubStatus.scheduled and not r.locked_private
    assert check([{"status": {"privacyStatus": "private"}}]).locked_private is True
    with pytest.raises(PublishError) as e:
        check([])
    assert e.value.retryable is False


def test_platform_and_mode():
    p = publisher(MagicMock())
    assert p.platform is Platform.youtube and p.mode == "api"


def test_auth_missing_files_have_instructions(tmp_path):
    with pytest.raises(AuthMissing) as e:
        load_youtube_service(tmp_path)
    assert "youtube_client_secret.json" in str(e.value)


def test_load_service_refreshes_and_resaves(tmp_path):
    (tmp_path / "youtube_client_secret.json").write_text("{}")
    (tmp_path / "youtube_token.json").write_text("{}")
    creds = MagicMock(expired=True, refresh_token="r", valid=False)
    creds.to_json.return_value = '{"refreshed": true}'
    with (
        patch(
            "bscode_studio.publish.youtube_auth.Credentials.from_authorized_user_file",
            return_value=creds,
        ),
        patch("bscode_studio.publish.youtube_auth.build", return_value="SVC") as b,
        patch("bscode_studio.publish.youtube_auth.Request"),
    ):
        assert load_youtube_service(tmp_path) == "SVC"
    creds.refresh.assert_called_once()
    assert (tmp_path / "youtube_token.json").read_text() == '{"refreshed": true}'
    assert b.call_args.args[:2] == ("youtube", "v3")


def test_connection_error_in_captions_keeps_video_id(tmp_path):
    svc = make_service()
    svc.captions.return_value.insert.return_value.execute.side_effect = ConnectionError("boom")
    res = publisher(svc).submit(make_ctx(tmp_path))
    assert res.external_id == "vid123"
    assert any("caption" in w.lower() for w in res.warnings)


def test_thumbnail_oserror_keeps_video_id(tmp_path):
    svc = make_service()
    svc.thumbnails.return_value.set.return_value.execute.side_effect = FileNotFoundError("x")
    res = publisher(svc).submit(make_ctx(tmp_path))
    assert res.external_id == "vid123" and any("thumbnail" in w.lower() for w in res.warnings)


@pytest.mark.parametrize("err", [http_error(503), None])
def test_status_read_failure_after_insert_keeps_video_id(tmp_path, err):
    svc = make_service()
    lst = svc.videos.return_value.list.return_value.execute
    if err:
        lst.side_effect = err
    else:
        lst.return_value = {"items": []}
    res = publisher(svc).submit(make_ctx(tmp_path))
    assert res.external_id == "vid123" and res.status is PubStatus.scheduled
    assert res.locked_private is False
    assert any("status unknown" in w.lower() for w in res.warnings)


def test_retry_exhausted_message_has_no_uri(tmp_path):
    secret_uri = "https://upload.example/session?upload_id=SECRET"
    err = HttpError(
        SimpleNamespace(status=503, reason="x", get=lambda *a: None), b"{}", uri=secret_uri
    )
    svc = make_service(chunks=[err] * 6)
    with pytest.raises(PublishError) as e:
        publisher(svc).submit(make_ctx(tmp_path))
    assert "SECRET" not in str(e.value) and "503" in str(e.value)


def test_save_token_atomic_keeps_old_on_failure(tmp_path):
    tok = tmp_path / "youtube_token.json"
    tok.write_text('{"v": "OLD"}')
    with patch("bscode_studio.publish.token_store.os.fdopen", side_effect=OSError("disk")):
        with pytest.raises(OSError):
            _save_token(tok, '{"v": "NEW"}')
    assert tok.read_text() == '{"v": "OLD"}'
    assert not list(tmp_path.glob("*.tmp"))
    _save_token(tok, '{"v": "NEW"}')
    assert json.loads(tok.read_text()) == {"v": "NEW"}


def test_corrupt_token_raises_auth_missing(tmp_path):
    (tmp_path / "youtube_token.json").write_text("not json")
    with pytest.raises(AuthMissing):
        load_youtube_service(tmp_path)


def _flow(refresh_token):
    flow = MagicMock()
    creds = MagicMock(refresh_token=refresh_token)
    creds.to_json.return_value = '{"ok": true}'
    flow.run_local_server.return_value = creds
    return flow


def test_auth_requests_offline_consent_and_saves(tmp_path):
    from bscode_studio.publish.youtube_auth import run_youtube_auth

    (tmp_path / "youtube_client_secret.json").write_text("{}")
    flow = _flow("r")
    with patch("bscode_studio.publish.youtube_auth.InstalledAppFlow") as f:
        f.from_client_secrets_file.return_value = flow
        run_youtube_auth(tmp_path)
    kw = flow.run_local_server.call_args.kwargs
    assert kw["prompt"] == "consent" and kw["access_type"] == "offline"
    assert (tmp_path / "youtube_token.json").read_text() == '{"ok": true}'


def test_auth_without_refresh_token_is_refused(tmp_path):
    from bscode_studio.publish.youtube_auth import run_youtube_auth

    (tmp_path / "youtube_client_secret.json").write_text("{}")
    with patch("bscode_studio.publish.youtube_auth.InstalledAppFlow") as f:
        f.from_client_secrets_file.return_value = _flow(None)
        with pytest.raises(AuthMissing) as e:
            run_youtube_auth(tmp_path)
    assert "refresh" in str(e.value).lower()
    assert not (tmp_path / "youtube_token.json").exists()


def test_save_token_uses_unique_temp_names(tmp_path):
    tok = tmp_path / "youtube_token.json"
    seen = []
    real = os.open

    def spy(path, *a, **k):
        seen.append(str(path))
        return real(path, *a, **k)

    with patch("bscode_studio.publish.token_store.os.open", spy):
        _save_token(tok, '{"v": "A"}')
        _save_token(tok, '{"v": "B"}')
    assert len(set(seen)) == 2 and json.loads(tok.read_text()) == {"v": "B"}


def test_auth_missing_from_factory_becomes_publish_error(tmp_path):
    def boom():
        raise AuthMissing("Missing youtube_token.json: run auth")

    with pytest.raises(PublishError) as e:
        YouTubePublisher(boom).submit(make_ctx(tmp_path))
    assert not e.value.retryable and "youtube_token.json" in str(e.value)
    with pytest.raises(PublishError):
        YouTubePublisher(boom).check("v1")


@pytest.mark.parametrize(
    "exc",
    [
        ssl.SSLError("eof"),
        socket.gaierror("dns"),
        OSError("net"),
        httplib2.ServerNotFoundError("x"),
    ],
)
def test_network_errors_are_retried_then_say_check_studio(tmp_path, exc):
    svc = make_service(chunks=[exc] * 6)
    with pytest.raises(PublishError) as e:
        publisher(svc, []).submit(make_ctx(tmp_path))
    assert e.value.retryable is True
    assert str(e.value).endswith("check YouTube Studio before retrying")
    assert svc.videos.return_value.insert.return_value.next_chunk.call_count == 6


@pytest.mark.parametrize("state", ["failed", "rejected", "deleted"])
def test_check_reports_upload_status_failures(state):
    svc = MagicMock()
    svc.videos.return_value.list.return_value.execute.return_value = {
        "items": [{"status": {"uploadStatus": state, "rejectionReason": "duplicate"}}]
    }
    with pytest.raises(PublishError) as e:
        publisher(svc).check("v1")
    assert not e.value.retryable and "duplicate" in str(e.value)
    assert svc.videos.return_value.list.call_args.kwargs["part"] == "status"


def test_the_metrics_token_is_separate_and_read_only(tmp_path, monkeypatch):
    from bscode_studio.publish import youtube_auth as ya

    asked = {}

    class Flow:
        def run_local_server(self, **kw):
            return type("C", (), {"refresh_token": "r", "to_json": lambda self: '{"token": "m"}'})()

    def from_file(path, scopes):
        asked["scopes"] = scopes
        return Flow()

    (tmp_path / ya.CLIENT_FILE).write_text("{}", encoding="utf-8")
    (tmp_path / ya.TOKEN_FILE).write_text('{"token": "publish"}', encoding="utf-8")
    monkeypatch.setattr(ya.InstalledAppFlow, "from_client_secrets_file", from_file)
    ya.run_youtube_auth(tmp_path, metrics=True)
    assert all(s.endswith(".readonly") for s in asked["scopes"])
    assert "publish" in (tmp_path / ya.TOKEN_FILE).read_text(encoding="utf-8")
    assert '"m"' in (tmp_path / ya.METRICS_TOKEN_FILE).read_text(encoding="utf-8")
