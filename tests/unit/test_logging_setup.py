from __future__ import annotations

import logging

from pydantic import SecretStr

from bscode_studio.config import Settings
from bscode_studio.logging_setup import RedactingFilter, setup_logging


def test_redacting_filter_masks_known_secrets_and_patterns(caplog):
    f = RedactingFilter(secrets=["s3cr3t-value"])
    rec = logging.LogRecord(
        "x",
        logging.INFO,
        "",
        0,
        "tok=s3cr3t-value auth=Bearer abc.def.ghi key=AIzaSyA1234567890abcdefghijklmnopqrstu",
        None,
        None,
    )
    f.filter(rec)
    msg = rec.getMessage()
    assert "s3cr3t-value" not in msg and "abc.def.ghi" not in msg and "AIza" not in msg
    assert "***" in msg


def test_redacting_filter_masks_oauth_and_key_value_patterns():
    f = RedactingFilter(secrets=[])
    rec = logging.LogRecord(
        "x", logging.INFO, "", 0, "t=ya29.a0-Abc_123 password=hunter2 API_KEY=zzz", None, None
    )
    f.filter(rec)
    msg = rec.getMessage()
    assert "ya29" not in msg and "hunter2" not in msg and "zzz" not in msg


def test_redacting_filter_masks_formatted_args():
    f = RedactingFilter(secrets=["s3cr3t-value"])
    rec = logging.LogRecord("x", logging.INFO, "", 0, "got %s", ("s3cr3t-value",), None)
    f.filter(rec)
    assert rec.getMessage() == "got ***"


def test_empty_secret_is_ignored():
    f = RedactingFilter(secrets=[""])
    rec = logging.LogRecord("x", logging.INFO, "", 0, "hello world", None, None)
    f.filter(rec)
    assert rec.getMessage() == "hello world"


def test_setup_logging_writes_redacted_file(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, gemini_api_key=SecretStr("my-gemini-secret"))
    root = logging.getLogger()
    before = list(root.handlers)
    setup_logging(s)
    try:
        logging.getLogger("bscode.test").warning("using my-gemini-secret now")
        for h in root.handlers:
            h.flush()
        text = (s.logs_dir / "studio.log").read_text(encoding="utf-8")
        assert "my-gemini-secret" not in text
        assert "***" in text
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_filter_does_not_raise_on_mismatched_args():
    f = RedactingFilter(secrets=["s3cr3t-value"])
    rec = logging.LogRecord("x", logging.INFO, "", 0, "no placeholders s3cr3t-value", ("a",), None)
    assert f.filter(rec) is True
    assert "s3cr3t-value" not in rec.getMessage()


def test_setup_logging_masks_secrets_in_tracebacks(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, gemini_api_key=SecretStr("my-gemini-secret"))
    root = logging.getLogger()
    before = list(root.handlers)
    setup_logging(s)
    try:
        try:
            raise RuntimeError("boom my-gemini-secret")
        except RuntimeError:
            logging.getLogger("bscode.test").exception("failed")
        for h in root.handlers:
            h.flush()
        text = (s.logs_dir / "studio.log").read_text(encoding="utf-8")
        assert "RuntimeError" in text
        assert "my-gemini-secret" not in text
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_uvicorn_access_log_is_redacted(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path)
    access = logging.getLogger("uvicorn.access")
    before_filters = list(access.filters)
    root = logging.getLogger()
    before = list(root.handlers)
    setup_logging(s)
    try:
        assert len(access.filters) == len(before_filters) + 1
        rec = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            (
                "1.2.3.4:5",
                "GET",
                "/auth/meta/callback?code=SECRETCODE&state=SECRETSTATE",
                "1.1",
                302,
            ),
            None,
        )
        for f in access.filters:
            f.filter(rec)
        msg = rec.getMessage()
        assert "SECRETCODE" not in msg and "SECRETSTATE" not in msg
        assert "/auth/meta/callback" in msg
    finally:
        access.filters[:] = before_filters
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_oauth_authorization_code_is_redacted():
    f = RedactingFilter(secrets=[])
    line = '"GET /?state=xyzSTATE&code=4/0AbCdEf-123_x&scope=https://example/auth HTTP/1.1"'
    out = f.redact(line)
    assert "4/0AbCdEf-123_x" not in out and "xyzSTATE" not in out
    assert "scope=" in out


def test_oauth_libraries_do_not_log_at_info(tmp_path, monkeypatch):
    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path))
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        setup_logging(Settings(_env_file=None))
        quiet = (
            "google_auth_oauthlib",
            "google_auth_oauthlib.flow",
            "oauthlib",
            "requests_oauthlib",
        )
        for name in quiet:
            assert not logging.getLogger(name).isEnabledFor(logging.INFO)
        logging.getLogger("google_auth_oauthlib.flow").info("GET /?state=s&code=4/0SECRETCODE")
        for h in root.handlers:
            h.flush()
        assert "SECRETCODE" not in (tmp_path / "logs" / "studio.log").read_text(encoding="utf-8")
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_filter_keeps_args_usable_by_uvicorn_access_formatter():
    from uvicorn.logging import AccessFormatter

    f = RedactingFilter(secrets=[])
    rec = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5", "GET", "/auth/meta/callback?code=X&state=Y", "1.1", 200),
        None,
    )
    assert f.filter(rec)
    assert isinstance(rec.args, tuple) and len(rec.args) == 5
    out = AccessFormatter(use_colors=False).format(rec)
    assert "code=X" not in out and "state=Y" not in out
    assert "GET" in out and "200" in out


def test_filter_redacts_dict_args():
    f = RedactingFilter(secrets=["topsecret"])
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "%(a)s", ({"a": "topsecret"},), None)
    assert f.filter(rec)
    assert rec.getMessage() == "***"


# --- noise: a phone that closes the connection ---------------------------------------------


def _asyncio_error(exc: Exception, message: str) -> logging.LogRecord:
    return logging.LogRecord(
        "asyncio", logging.ERROR, __file__, 1, message, None, (type(exc), exc, None)
    )


def test_a_connection_closed_by_the_browser_is_not_an_error():
    from bscode_studio.logging_setup import drop_closed_connections

    lost = "Exception in callback _ProactorBasePipeTransport._call_connection_lost()"
    assert drop_closed_connections(_asyncio_error(ConnectionResetError(10054, "x"), lost)) is False
    assert (
        drop_closed_connections(_asyncio_error(ConnectionAbortedError(10053, "x"), lost)) is False
    )
    # anything else still reaches the log
    assert drop_closed_connections(_asyncio_error(ValueError("x"), lost)) is True
    other = "Exception in callback publish()"
    assert drop_closed_connections(_asyncio_error(ConnectionResetError(10054, "x"), other)) is True
    plain = logging.LogRecord("asyncio", logging.ERROR, __file__, 1, lost, None, None)
    assert drop_closed_connections(plain) is True


def test_the_filter_is_installed_once(tmp_path):
    from bscode_studio import logging_setup
    from bscode_studio.config import Settings

    root = logging.getLogger()
    before = list(root.handlers)
    try:
        for _ in range(2):
            logging_setup.setup_logging(Settings(_env_file=None, data_dir=tmp_path))
        filters = logging.getLogger("asyncio").filters
        assert filters.count(logging_setup.drop_closed_connections) == 1
    finally:
        for h in [h for h in root.handlers if h not in before]:
            root.removeHandler(h)
            h.close()
