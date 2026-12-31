"""Thin Graph API client for Instagram/Facebook APIs with error mapping.

By default the token travels in the ``Authorization`` header; with ``token_in_query=True``
(used by ``graph.instagram.com``) it is sent as the ``access_token`` query parameter and no
``Authorization`` header is added. Error messages never carry the token or URLs with query
strings.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from bscode_studio.publish.base import PublishError
from bscode_studio.publish.token_store import token_id

GRAPH_HOST = "https://graph.facebook.com"
AUTH_CODE = 190
RETRYABLE_CODES = frozenset({1, 2, 4, 17, 32, 341, 368, 613})
PROCESSING_FAILED = "ProcessingFailedError"
AUTH_MESSAGE = "Reconecta Meta en el panel (token inválido o revocado)"


class MetaAuthError(PublishError):
    """Token invalid or revoked; a human must reconnect Meta.

    ``rejected`` is the ``token_id`` of the refused token, so a late answer about an old token
    cannot mark the one saved by a reconnection in the meantime.
    """

    def __init__(
        self,
        message: str = AUTH_MESSAGE,
        http_status: int | None = None,
        rejected: str | None = None,
    ) -> None:
        super().__init__(message, retryable=False, code=AUTH_CODE, http_status=http_status)
        self.rejected = rejected


class UploadProcessingFailed(PublishError):
    """rupload answered ``ProcessingFailedError``.

    Meta marks it ``retriable: false`` but it is intermittent, and the bytes often land
    anyway: callers should check the container status instead of failing outright.
    """

    def __init__(self, message: str, http_status: int | None = None) -> None:
        super().__init__(message, retryable=True, http_status=http_status)


def _read_from(file: Path, offset: int) -> bytes:
    # rupload rejects chunked bodies (needs Content-Length); Shorts are a few MB, so a
    # single in-memory body is fine.
    with file.open("rb") as fh:
        fh.seek(offset)
        return fh.read()


class GraphClient:
    def __init__(
        self,
        version: str,
        token: str,
        http: httpx.Client | None = None,
        timeout: float = 60,
        *,
        host: str = GRAPH_HOST,
        token_in_query: bool = False,
    ) -> None:
        self.version = version
        self._base = f"{host.rstrip('/')}/{version}"
        self._token = token
        self._token_in_query = token_in_query
        self._owns_http = http is None
        self._http = http or httpx.Client(timeout=timeout)
        self._timeout = timeout

    def close(self) -> None:
        """Close the underlying client when this GraphClient created it (idempotent)."""
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> GraphClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get(self, path: str, **params: object) -> dict:
        return self._request("GET", f"{self._base}/{path.lstrip('/')}", params=params or None)

    def post(self, path: str, data: dict | None = None, params: dict | None = None) -> dict:
        return self._request(
            "POST", f"{self._base}/{path.lstrip('/')}", data=data, params=params or None
        )

    def post_file(self, path: str, file: Path, data: dict | None = None) -> dict:
        with file.open("rb") as fh:
            return self._request(
                "POST",
                f"{self._base}/{path.lstrip('/')}",
                data=data,
                files={"source": (file.name, fh)},
            )

    def rupload(
        self,
        url: str,
        file: Path,
        offset: int = 0,
        extra_headers: dict | None = None,
    ) -> dict:
        headers = {
            "Authorization": f"OAuth {self._token}",
            "offset": str(offset),
            "file_size": str(file.stat().st_size),
            **(extra_headers or {}),
        }
        return self._request("POST", url, headers=headers, content=_read_from(file, offset))

    def _request(self, method: str, url: str, **kwargs: object) -> dict:
        headers = kwargs.pop("headers", None)
        if self._token_in_query:
            params = dict(kwargs.pop("params", None) or {})
            params["access_token"] = self._token
            kwargs["params"] = params
        elif not headers:
            headers = {"Authorization": f"Bearer {self._token}"}
        try:
            resp = self._http.request(method, url, headers=headers, timeout=self._timeout, **kwargs)
        except httpx.TransportError as exc:
            # Type name only: exception text may embed the request URL.
            raise PublishError(
                f"Error de red hablando con Meta ({type(exc).__name__})", retryable=True
            ) from None
        return self._parse(resp)

    def _sanitize(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def _parse(self, resp: httpx.Response) -> dict:
        try:
            body = resp.json()
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            raise self._graph_error(error, resp.status_code)
        # rupload reports failures as {"debug_info": {"message", "retriable", ...}}.
        debug = body.get("debug_info") if isinstance(body, dict) else None
        if isinstance(debug, dict) and resp.status_code >= 400:
            raw_msg = self._sanitize(str(debug.get("message", "")))[:300]
            message = f"Meta respondió HTTP {resp.status_code}: {raw_msg}"
            if debug.get("type") == PROCESSING_FAILED:
                raise UploadProcessingFailed(message, http_status=resp.status_code)
            raise PublishError(
                message,
                retryable=bool(debug.get("retriable")) or resp.status_code >= 500,
                http_status=resp.status_code,
            )
        if resp.status_code == 429 or resp.status_code >= 500:
            raise PublishError(
                f"Meta respondió HTTP {resp.status_code}",
                retryable=True,
                http_status=resp.status_code,
            )
        if resp.status_code >= 400:
            raise PublishError(
                f"Meta respondió HTTP {resp.status_code}",
                retryable=False,
                http_status=resp.status_code,
            )
        return body if isinstance(body, dict) else {}

    def _graph_error(self, error: dict, status: int) -> PublishError:
        code = error.get("code")
        if code == AUTH_CODE:
            return MetaAuthError(http_status=status, rejected=token_id(self._token))
        message = self._sanitize(str(error.get("message") or "error desconocido"))
        retryable = (
            code in RETRYABLE_CODES
            or bool(error.get("is_transient"))
            or status == 429
            or status >= 500
        )
        subcode = error.get("error_subcode")
        return PublishError(
            f"Meta (código {code}): {message}",
            retryable=retryable,
            code=code if isinstance(code, int) else None,
            subcode=subcode if isinstance(subcode, int) else None,
            http_status=status,
        )
