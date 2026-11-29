"""YouTube OAuth: one-time interactive consent, then silent token refresh.

Files live only in ``secrets_dir``. Tokens are never logged or put in messages.
"""

from __future__ import annotations

import contextlib
import os
import uuid
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import Resource, build

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
CLIENT_FILE = "youtube_client_secret.json"
TOKEN_FILE = "youtube_token.json"


class AuthMissing(Exception):
    """Credentials are missing or unusable; the message tells the human what to do."""


def _save_token(path: Path, payload: str) -> None:
    """Atomic write: temp file in the same dir (0600 where supported), then os.replace."""
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            fh = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with fh:
            fh.write(payload)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def run_youtube_auth(secrets_dir: Path) -> None:
    client = secrets_dir / CLIENT_FILE
    if not client.exists():
        raise AuthMissing(
            f"Missing {CLIENT_FILE} in the secrets directory. Create an OAuth client "
            "(type: Desktop app) in Google Cloud Console, enable the YouTube Data API v3, "
            f"download the JSON and save it there as {CLIENT_FILE}."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES)
    creds = flow.run_local_server(
        port=0, open_browser=True, prompt="consent", access_type="offline"
    )
    if not creds.refresh_token:
        raise AuthMissing(
            "Google returned no refresh token, so the upload would stop working within an hour. "
            "Remove this app at https://myaccount.google.com/permissions and run the YouTube "
            "auth command again (consent must be granted again to get a refresh token)."
        )
    _save_token(secrets_dir / TOKEN_FILE, creds.to_json())


def load_youtube_service(secrets_dir: Path) -> Resource:
    token = secrets_dir / TOKEN_FILE
    if not token.exists():
        raise AuthMissing(
            f"Missing {TOKEN_FILE}. Put {CLIENT_FILE} in the secrets directory and run the "
            "YouTube auth command once to authorize the channel."
        )
    try:
        creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    except (ValueError, KeyError, OSError) as exc:
        raise AuthMissing(
            f"{TOKEN_FILE} is unreadable or corrupt; delete it and rerun the YouTube auth command."
        ) from exc
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:  # google.auth.exceptions.RefreshError and transport errors
                raise AuthMissing(
                    "The YouTube token could not be refreshed; run the YouTube auth command again."
                ) from exc
            _save_token(token, creds.to_json())
        else:
            raise AuthMissing("The YouTube token is invalid; run the YouTube auth command again.")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)
