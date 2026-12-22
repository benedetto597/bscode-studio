"""Bring a pasted link (YouTube, Reel, TikTok) to disk with yt-dlp, without any account.

Never uses cookies or a login: what the site does not show to a visitor is refused with a message
that asks for the file instead."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from bscode_studio.render.engine import _kill_tree, build_worker_env
from bscode_studio.terminal_art.spec import TerminalArtError
from bscode_studio.voice.clean import _resolve as resolve_binary

log = logging.getLogger(__name__)

HOSTS = ("youtube.com", "youtu.be", "instagram.com", "tiktok.com")
EXTRACTORS = "youtube,instagram,tiktok,vm.tiktok"
MAX_MINUTES = 20
MAX_SIZE = "300M"
TIMEOUT = 300
ASK_FILE = "Descárgalo tú y súbelo como archivo."

_REASONS = (
    (
        r"does not pass filter|max-filesize",
        f"El video del link dura más de {MAX_MINUTES} minutos o pesa demasiado. "
        "Sube solo el trozo como archivo.",
    ),
    (
        r"log ?in|sign in|cookies|rate.?limit|not a bot|empty media response|private|age",
        f"El sitio pide iniciar sesión para ver ese link. {ASK_FILE}",
    ),
    (
        r"no video|unsupported url|no suitable extractor",
        f"Ese link no lleva a un video. {ASK_FILE}",
    ),
    (r"unavailable|not available|removed|404", f"Ese video no está disponible. {ASK_FILE}"),
)


def check_link(url: str) -> str:
    """The cleaned link. Only https pages of the supported sites are accepted."""
    url = (url or "").strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError as exc:
        raise TerminalArtError("El link no es válido") from exc
    known = any(host == h or host.endswith("." + h) for h in HOSTS)
    if parts.scheme != "https" or not known or port or parts.username or re.search(r"\s", url):
        raise TerminalArtError("Solo acepto links https de YouTube, Instagram o TikTok")
    return url


def _command(url: str, folder: Path, *, audio_only: bool) -> list[str]:
    cmd = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-cache-dir"]
    cmd += ["--use-extractors", EXTRACTORS, "--playlist-items", "1", "--no-progress"]
    cmd += ["--match-filters", f"!is_live & duration <=? {MAX_MINUTES * 60}"]
    cmd += ["--max-filesize", MAX_SIZE, "--socket-timeout", "20", "--retries", "3"]
    cmd += ["--no-mtime", "--no-part", "--ffmpeg-location", resolve_binary("ffmpeg")]
    node = shutil.which("node")
    if node:  # YouTube needs a JavaScript runtime
        cmd += ["--js-runtimes", f"node:{node}"]
    if audio_only:
        cmd += ["-f", "ba/b"]
    else:
        cmd += ["-f", "bv*+ba/b", "-S", "res:480,vcodec:h264", "--merge-output-format", "mp4/mkv"]
    return [*cmd, "-P", str(folder), "-o", "download.%(ext)s", "--", url]


def _explain(output: str) -> str:
    lines = [x for x in output.splitlines() if re.search("ERROR|filter|max-filesize", x)]
    errors = "\n".join(lines).lower()
    for pattern, message in _REASONS:
        if re.search(pattern, errors):
            return message
    return f"No pude descargar ese link. {ASK_FILE}"


def fetch_link(url: str, folder: Path, *, audio_only: bool = False) -> Path:
    """Download ``url`` and leave it alone in ``folder``, which is replaced only when whole."""
    url, final = check_link(url), Path(folder)
    folder = final.with_name(final.name + "-tmp")
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        name = _download(url, folder, audio_only=audio_only).name
        shutil.rmtree(final, ignore_errors=True)
        folder.replace(final)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return final / name


def _download(url: str, folder: Path, *, audio_only: bool) -> Path:
    proc = subprocess.Popen(
        _command(url, folder, audio_only=audio_only),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=build_worker_env(),  # nothing of the studio's secrets reaches the downloader
    )
    try:
        raw, _ = proc.communicate(timeout=TIMEOUT)
    except BaseException as exc:
        _kill_tree(proc)
        if isinstance(exc, subprocess.TimeoutExpired):
            raise TerminalArtError(f"La descarga tardó demasiado. {ASK_FILE}") from None
        raise
    output = raw.decode("utf-8", errors="replace")
    files = [p for p in folder.glob("download.*") if p.stat().st_size > 0]
    if proc.returncode != 0 or len(files) != 1 or "max-filesize" in output:
        log.warning("yt-dlp failed (%s): %s", proc.returncode, output[-600:])
        raise TerminalArtError(_explain(output))
    return files[0]
