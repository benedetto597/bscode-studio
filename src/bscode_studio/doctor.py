"""Health checks behind ``bscode-studio doctor``."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from bscode_studio.art.accounts import art_registry, art_token_usable, load_art_token
from bscode_studio.backup import read_status
from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.config import Settings
from bscode_studio.publish.meta_auth import load_meta_token
from bscode_studio.publish.tiktok_auth import load_tiktok_token
from bscode_studio.publish.youtube_auth import TOKEN_FILE, AuthMissing
from bscode_studio.visuals.gemini_cli import resolve_binary
from bscode_studio.voice.clean import FFmpegError, _resolve

GB = 1024**3
FONT_SUFFIXES = {".ttf", ".otf"}
BACKUP_MAX_AGE = timedelta(days=3)  # the PC may be off for a weekend


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    required: bool = True  # a failed non-required check is only a warning


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=15)


def _binary(name: str, argv: list[str], *, required: bool = True) -> Check:
    try:
        proc = _run(argv)
    except FileNotFoundError:
        return Check(name, False, f"{argv[0]} not found on PATH", required)
    except Exception as exc:  # timeout etc.
        return Check(name, False, f"{type(exc).__name__}: {exc}", required)
    out = (proc.stdout or proc.stderr or "").strip().splitlines()
    first = out[0] if out else ""
    return Check(name, proc.returncode == 0, first[:120] or f"exit {proc.returncode}", required)


def _which(name: str) -> Check:
    try:
        return Check(name, True, _resolve(name))  # PATH, then the WinGet Links fallback
    except FFmpegError:
        return Check(name, False, f"{name} not found on PATH")


def _writable(path: Path, name: str = "data dir writable") -> Check:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".doctor-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return Check(name, False, f"{path}: {exc}")
    return Check(name, True, str(path))


def _backup_check(settings: Settings, now: datetime | None = None) -> Check:
    def warn(detail: str) -> Check:
        return Check("backup", False, detail, required=False)

    status = read_status(settings.data_dir)
    if status is None:
        return warn("todavía no hay ninguna copia de respaldo")
    try:
        last_ok = datetime.fromisoformat(status["last_ok_at"]) if status["last_ok_at"] else None
        age = (now or datetime.now(UTC)) - last_ok if last_ok else None
        day = (
            last_ok.astimezone(ZoneInfo(settings.timezone)).date().isoformat()
            if last_ok
            else "ninguna"
        )
        if status["status"] != "ok":
            return warn(f"{status['detail']}. Última copia buena: {day}")
        if age is None or age > BACKUP_MAX_AGE:
            return warn(f"la última copia buena es del {day}")
        if not status["secrets"]:
            return warn(f"copia del {day}, sin las claves: falta elegir la frase del respaldo")
    except (KeyError, TypeError, ValueError):
        return warn("no se puede leer el estado del respaldo")
    return Check("backup", True, f"copia del {day}, con las claves cifradas", required=False)


def run_checks(settings: Settings) -> list[Check]:
    checks = [_which("ffmpeg"), _which("ffprobe")]

    fonts = [
        p for p in (DEFAULT_BRAND_DIR / "fonts").rglob("*") if p.suffix.lower() in FONT_SUFFIXES
    ]
    checks.append(Check("fonts present", bool(fonts), f"{len(fonts)} font files"))

    checks.append(_writable(settings.data_dir))

    radar = settings.radar_db_path
    checks.append(
        Check(
            "radar DB",
            radar.is_file(),
            str(radar) if radar.is_file() else f"missing: {radar}",
            required=False,
        )
    )

    checks.append(_backup_check(settings))

    if settings.gitleaks_path is not None:
        g = settings.gitleaks_path
        checks.append(
            Check(
                "gitleaks",
                g.is_file(),
                str(g) if g.is_file() else f"GITLEAKS_PATH set but not a file: {g}",
                required=False,
            )
        )
    sec = settings.secrets_dir
    if not sec.is_absolute():
        checks.append(Check("secrets dir", False, f"not absolute: {sec}", settings.enable_youtube))
    else:
        w = _writable(sec, "secrets dir")
        checks.append(Check(w.name, w.ok, w.detail, settings.enable_youtube))

    token = settings.secrets_dir / TOKEN_FILE
    checks.append(
        Check(
            "YouTube token",
            token.is_file(),
            "present" if token.is_file() else "missing: run `bscode-studio auth youtube`",
            required=False,
        )
    )

    meta_required = settings.enable_instagram or settings.enable_facebook
    try:
        mt = load_meta_token(settings.secrets_dir)
        detail = f"{mt.page_name} · @{mt.ig_username}" if mt.ig_username else mt.page_name
        if mt.revoked_at is not None:
            checks.append(Check("Meta", False, "desconectado — reconecta", meta_required))
        elif settings.enable_instagram and not mt.ig_user_id:
            checks.append(
                Check("Meta", False, "Instagram Business no vinculado a la Página", meta_required)
            )
        else:
            checks.append(Check("Meta", True, detail, meta_required))
    except AuthMissing:
        checks.append(
            Check("Meta", False, "no conectado: usa Conectar Meta en el panel", meta_required)
        )

    for account in art_registry(settings):
        token = load_art_token(settings.secrets_dir, account.key)
        ok = art_token_usable(account, token)
        detail = f"conectada ({account.page})" if ok else "sin permiso: autorízala en Estado"
        checks.append(Check(f"Arte: {account.key}", ok, detail, required=False))

    tiktok_required = settings.enable_tiktok
    try:
        tt = load_tiktok_token(settings.secrets_dir)
        if tt.revoked_at is not None:
            checks.append(Check("TikTok", False, "desconectado — reconecta", tiktok_required))
        elif tt.refresh_expires_at is not None and tt.refresh_expires_at <= datetime.now(UTC):
            checks.append(Check("TikTok", False, "sesión caducada — reconecta", tiktok_required))
        else:
            label = f"{tt.open_id[:8]}…" if len(tt.open_id) > 8 else tt.open_id
            checks.append(Check("TikTok", True, f"conectado ({label})", tiktok_required))
    except AuthMissing:
        checks.append(
            Check("TikTok", False, "no conectado: usa Conectar TikTok en el panel", tiktok_required)
        )

    pw = settings.playwright_browsers_path
    found = pw is not None and pw.is_dir() and any(pw.glob("chromium*"))
    checks.append(
        Check(
            "playwright chromium",
            found,
            str(pw)
            if found
            else f"not found under {pw}: run `python -m playwright install chromium`"
            " with PLAYWRIGHT_BROWSERS_PATH set to it",
            required=True,  # every video, lyrics clip and cover renders in Chromium
        )
    )

    checks.append(_binary("gh auth", ["gh", "auth", "status"]))
    if "claude" in settings.author_order:
        checks.append(_binary("claude binary", [settings.claude_bin, "--version"]))
    checks.append(
        _binary(
            "Gemini (imágenes)",
            [resolve_binary(settings.agy_bin), "--version"],
            required=False,
        )
    )
    checks.append(_binary("tailscale", ["tailscale", "ip", "-4"], required=False))

    try:
        base = settings.data_dir if settings.data_dir.exists() else Path.home()
        free_gb = shutil.disk_usage(base).free / GB
        checks.append(
            Check(
                "free disk",
                free_gb >= settings.min_free_disk_gb,
                f"{free_gb:.1f} GB free (min {settings.min_free_disk_gb})",
            )
        )
    except OSError as exc:
        checks.append(Check("free disk", False, str(exc)))
    return checks
