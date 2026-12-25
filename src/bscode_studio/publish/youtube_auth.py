"""YouTube OAuth: one-time interactive consent, then silent token refresh.

Files live only in ``secrets_dir``. Tokens are never logged or put in messages.
"""

from __future__ import annotations

import json
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import Resource, build

from bscode_studio.publish.token_store import save_json_atomic

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
CLIENT_FILE = "youtube_client_secret.json"
TOKEN_FILE = "youtube_token.json"
# Metrics use their own token: asking for more scopes on the publishing one could break uploads.
METRICS_SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]
METRICS_TOKEN_FILE = "youtube_metrics_token.json"


class AuthMissing(Exception):
    """Credentials are missing or unusable; the message tells the human what to do."""

    rejected: str | None = None  # ``token_id`` of the token the platform refused, when known


def _save_token(path: Path, payload: str) -> None:
    """Atomic write via the shared token store."""
    save_json_atomic(path, json.loads(payload))


def run_youtube_auth(secrets_dir: Path, *, metrics: bool = False) -> None:
    client = secrets_dir / CLIENT_FILE
    if not client.exists():
        raise AuthMissing(
            f"Missing {CLIENT_FILE} in the secrets directory. Create an OAuth client "
            "(type: Desktop app) in Google Cloud Console, enable the YouTube Data API v3, "
            f"download the JSON and save it there as {CLIENT_FILE}."
        )
    flow = InstalledAppFlow.from_client_secrets_file(
        str(client), METRICS_SCOPES if metrics else SCOPES
    )
    creds = flow.run_local_server(
        port=0, open_browser=True, prompt="consent", access_type="offline"
    )
    if not creds.refresh_token:
        raise AuthMissing(
            "Google returned no refresh token, so the upload would stop working within an hour. "
            "Remove this app at https://myaccount.google.com/permissions and run the YouTube "
            "auth command again (consent must be granted again to get a refresh token)."
        )
    _save_token(secrets_dir / (METRICS_TOKEN_FILE if metrics else TOKEN_FILE), creds.to_json())


def load_credentials(
    secrets_dir: Path, token_file: str = TOKEN_FILE, scopes: list[str] = SCOPES
) -> Credentials:
    """Return usable credentials, refreshing and saving them when they expired."""
    token = secrets_dir / token_file
    if not token.exists():
        raise AuthMissing(
            f"Missing {token_file}. Put {CLIENT_FILE} in the secrets directory and run the "
            "YouTube auth command once to authorize the channel."
        )
    try:
        creds = Credentials.from_authorized_user_file(str(token), scopes)
    except (ValueError, KeyError, OSError) as exc:
        raise AuthMissing(
            f"{token_file} is unreadable or corrupt; delete it and rerun the YouTube auth command."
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
    return creds


def load_youtube_service(secrets_dir: Path) -> Resource:
    return build("youtube", "v3", credentials=load_credentials(secrets_dir), cache_discovery=False)
