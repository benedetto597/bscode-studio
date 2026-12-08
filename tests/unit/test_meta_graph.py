from __future__ import annotations

import httpx
import pytest
import respx

from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError

TOKEN = "fake-token-abc123"
BASE = "https://graph.facebook.com/v23.0"


@pytest.fixture
def client():
    with httpx.Client() as http:
        yield GraphClient("v23.0", TOKEN, http=http)


@respx.mock
def test_get_200_returns_json_with_bearer_and_params(client):
    route = respx.get(f"{BASE}/me/accounts").mock(
        return_value=httpx.Response(200, json={"data": [1]})
    )
    assert client.get("me/accounts", fields="id,name") == {"data": [1]}
    req = route.calls.last.request
    assert req.headers["Authorization"] == f"Bearer {TOKEN}"
    assert req.url.params["fields"] == "id,name"
    assert "access_token" not in str(req.url)
    assert TOKEN not in str(req.url)


@respx.mock
def test_post_sends_form_data_and_params(client):
    route = respx.post(f"{BASE}/123/media").mock(return_value=httpx.Response(200, json={"id": "9"}))
    assert client.post("/123/media", data={"caption": "hi"}, params={"x": "1"}) == {"id": "9"}
    req = route.calls.last.request
    assert b"caption=hi" in req.content
    assert req.url.params["x"] == "1"


@respx.mock
def test_code_190_is_auth_error_non_retryable(client):
    respx.get(f"{BASE}/me").mock(
        return_value=httpx.Response(400, json={"error": {"code": 190, "message": "expired"}})
    )
    with pytest.raises(MetaAuthError) as e:
        client.get("me")
    assert e.value.retryable is False
    assert "Reconecta Meta" in str(e.value)


@respx.mock
def test_code_4_transient_is_retryable(client):
    respx.get(f"{BASE}/me").mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 4, "is_transient": True, "message": "slow down"}}
        )
    )
    with pytest.raises(PublishError) as e:
        client.get("me")
    assert e.value.retryable is True


@respx.mock
def test_unknown_code_with_is_transient_is_retryable(client):
    respx.get(f"{BASE}/me").mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 999, "is_transient": True, "message": "x"}}
        )
    )
    with pytest.raises(PublishError) as e:
        client.get("me")
    assert e.value.retryable is True


@respx.mock
def test_code_100_non_retryable_includes_graph_message(client):
    respx.post(f"{BASE}/1/media").mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 100, "message": "Invalid parameter foo"}}
        )
    )
    with pytest.raises(PublishError) as e:
        client.post("1/media", data={})
    assert e.value.retryable is False
    assert not isinstance(e.value, MetaAuthError)
    assert "Invalid parameter foo" in str(e.value)


@pytest.mark.parametrize("status", [429, 500, 502, 503])
@respx.mock
def test_http_status_retryable(client, status):
    respx.get(f"{BASE}/me").mock(return_value=httpx.Response(status, text="oops"))
    with pytest.raises(PublishError) as e:
        client.get("me")
    assert e.value.retryable is True


@respx.mock
def test_other_4xx_without_json_non_retryable(client):
    respx.get(f"{BASE}/me").mock(return_value=httpx.Response(404, text="nope"))
    with pytest.raises(PublishError) as e:
        client.get("me")
    assert e.value.retryable is False


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("boom"),
        httpx.ReadTimeout("slow"),
        httpx.RemoteProtocolError("bad"),
    ],
)
@respx.mock
def test_transport_errors_retryable_and_no_leak(client, exc):
    respx.get(f"{BASE}/me").mock(side_effect=exc)
    with pytest.raises(PublishError) as e:
        client.get("me", secret_param="zzz")
    assert e.value.retryable is True
    assert TOKEN not in str(e.value)
    assert "?" not in str(e.value) and "zzz" not in str(e.value)


@respx.mock
def test_token_never_in_error_message(client):
    respx.get(f"{BASE}/me").mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 100, "message": f"bad token {TOKEN} here"}}
        )
    )
    with pytest.raises(PublishError) as e:
        client.get("me")
    assert TOKEN not in str(e.value)


@respx.mock
def test_error_body_with_200_status_is_error(client):
    respx.get(f"{BASE}/me").mock(
        return_value=httpx.Response(200, json={"error": {"code": 100, "message": "m"}})
    )
    with pytest.raises(PublishError):
        client.get("me")


@respx.mock
def test_rupload_headers_and_streamed_body(client, tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0123456789")
    url = "https://rupload.facebook.com/ig-api-upload/v23.0/777"
    route = respx.post(url).mock(return_value=httpx.Response(200, json={"success": True}))
    assert client.rupload(url, f, extra_headers={"X-Extra": "1"}) == {"success": True}
    req = route.calls.last.request
    assert req.headers["Authorization"] == f"OAuth {TOKEN}"
    assert req.headers["offset"] == "0"
    assert req.headers["file_size"] == "10"
    assert req.headers["X-Extra"] == "1"
    assert req.content == b"0123456789"


@respx.mock
def test_rupload_offset_sends_remaining_bytes(client, tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0123456789")
    url = "https://rupload.facebook.com/x"
    route = respx.post(url).mock(return_value=httpx.Response(200, json={}))
    client.rupload(url, f, offset=4)
    req = route.calls.last.request
    assert req.headers["offset"] == "4" and req.headers["file_size"] == "10"
    assert req.content == b"456789"


@respx.mock
def test_graph_error_exposes_code_subcode_http_status(client):
    respx.get(f"{BASE}/x").mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 100, "error_subcode": 33, "message": "gone"}}
        )
    )
    with pytest.raises(PublishError) as e:
        client.get("x")
    assert (e.value.code, e.value.subcode, e.value.http_status) == (100, 33, 400)


@respx.mock
def test_http_error_without_body_exposes_http_status(client):
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(404))
    with pytest.raises(PublishError) as e:
        client.get("x")
    assert e.value.http_status == 404 and e.value.code is None


@respx.mock
def test_auth_error_exposes_code(client):
    respx.get(f"{BASE}/x").mock(
        return_value=httpx.Response(401, json={"error": {"code": 190, "message": "m"}})
    )
    with pytest.raises(MetaAuthError) as e:
        client.get("x")
    assert e.value.code == 190 and e.value.http_status == 401


@respx.mock
def test_post_never_auto_retries(client):
    route = respx.post(f"{BASE}/1/media_publish").mock(return_value=httpx.Response(500))
    with pytest.raises(PublishError):
        client.post("1/media_publish", data={"creation_id": "C"})
    assert route.call_count == 1


def test_close_closes_only_an_owned_http_client():
    owned = GraphClient("v23.0", TOKEN)
    owned.close()
    assert owned._http.is_closed
    with httpx.Client() as http:
        shared = GraphClient("v23.0", TOKEN, http=http)
        shared.close()
        assert not http.is_closed


def test_context_manager_closes_owned_client():
    with GraphClient("v23.0", TOKEN) as gc:
        http = gc._http
    assert http.is_closed


@respx.mock
def test_rupload_sends_content_length_not_chunked(client, tmp_path):
    # Meta's rupload rejects chunked bodies: "expected either both Content-Length and
    # X-Entity-Length, or Transfer-Encoding alone" (real API, spike 2026-12-01).
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0123456789")
    url = "https://rupload.facebook.com/ig-api-upload/v23.0/777"
    route = respx.post(url).mock(return_value=httpx.Response(200, json={"success": True}))
    client.rupload(url, f, offset=4)
    req = route.calls.last.request
    assert req.headers["Content-Length"] == "6"
    assert "Transfer-Encoding" not in req.headers


@respx.mock
def test_rupload_debug_info_message_is_surfaced(client, tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    url = "https://rupload.facebook.com/x"
    body = {
        "debug_info": {"retriable": False, "type": "ParameterValidationError", "message": "bad hdr"}
    }
    respx.post(url).mock(return_value=httpx.Response(400, json=body))
    with pytest.raises(PublishError) as e:
        client.rupload(url, f)
    assert "bad hdr" in str(e.value) and e.value.retryable is False and e.value.http_status == 400


@respx.mock
def test_rupload_processing_failed_is_a_distinct_retryable_error(client, tmp_path):
    # Seen live 2026-12-08: Meta answers 400 ProcessingFailedError (retriable:false) even
    # when the bytes landed and the container later reaches FINISHED.
    from bscode_studio.publish.meta_graph import UploadProcessingFailed

    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    url = "https://rupload.facebook.com/x"
    body = {
        "debug_info": {
            "retriable": False,
            "type": "ProcessingFailedError",
            "message": "Request processing failed",
        }
    }
    respx.post(url).mock(return_value=httpx.Response(400, json=body))
    with pytest.raises(UploadProcessingFailed) as e:
        client.rupload(url, f)
    assert isinstance(e.value, PublishError)
    assert e.value.retryable is True and e.value.http_status == 400
    assert "Request processing failed" in str(e.value)
