"""Daily backup of the data folder to another disk, and its restore.

``run`` writes one snapshot, rotates the old ones and leaves ``backup_status.json`` for the panel.
It never loads the rest of the studio: it has to work when the studio does not.
"""

from __future__ import annotations

import io
import logging
import sqlite3
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from bscode_studio.backup import retention, snapshot, vault
from bscode_studio.backup.errors import BackupError
from bscode_studio.publish.token_store import load_json, save_json_atomic

__all__ = ["STATUS_FILE", "BackupError", "Result", "read_status", "restore", "run"]

log = logging.getLogger(__name__)

STATUS_FILE = "backup_status.json"
ENV_NAME = "studio.env"
_README = """\
Respaldo de BSCode Studio
=========================

Cada carpeta de «snapshots» es una copia completa (fecha y hora en UTC). Los archivos que no
cambiaron ocupan espacio una sola vez. No edites nada aquí dentro: un cambio en un archivo
afecta a todas las copias que lo comparten.

- data\\          los datos: bases, medios y radar.
- secrets.enc    las claves y el .env, cifrados. Solo se abren con la frase del respaldo.
- manifest.json  la lista de archivos, para comprobar que no se dañaron.

Para restaurar en una carpeta vacía, desde la carpeta de bscode-studio y en una sola línea:

    .venv\\Scripts\\python.exe -m bscode_studio.backup restore
        --from "{dest}" --to "C:\\ruta\\nueva"

Sin el programa: copia «data» a su sitio. Las bases y los medios no necesitan nada más.
"""


@dataclass
class Result:
    status: str  # ok | partial
    snapshot: Path
    secrets: bool
    skipped: list[str]
    files: int
    new_bytes: int
    removed: int


def read_status(data_dir: Path) -> dict | None:
    return load_json(data_dir / STATUS_FILE)


def _write_status(data_dir: Path, now: datetime, **values: object) -> None:
    before = read_status(data_dir) or {}
    good = values["status"] == "ok"
    payload = {
        "at": now.isoformat(),
        **values,
        "last_ok_at": now.isoformat() if good else before.get("last_ok_at"),
    }
    try:
        save_json_atomic(data_dir / STATUS_FILE, payload)
    except OSError as exc:
        log.warning("backup: status not saved (%s)", type(exc).__name__)


def _bundle(secrets_dir: Path, env_file: Path | None) -> bytes:
    """Tar of the secrets folder and the ``.env``, built in memory: never in clear on a disk."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        if secrets_dir.is_dir():
            for path in sorted(p for p in secrets_dir.rglob("*") if p.is_file()):
                name = path.relative_to(secrets_dir).as_posix()
                tar.add(path, arcname=f"secrets/{name}", recursive=False)
        if env_file is not None and env_file.is_file():
            tar.add(env_file, arcname=f"secrets/{ENV_NAME}", recursive=False)
    return buf.getvalue()


def _check_destination(data_dir: Path, dest: Path) -> None:
    if dest.resolve().is_relative_to(data_dir.resolve()):
        raise BackupError("El respaldo no puede guardarse dentro de los mismos datos")
    if not dest.parent.is_dir():
        raise BackupError(
            f"No se encuentra el disco de respaldo ({dest.parent}): conéctalo; "
            "la copia se repite en la próxima ejecución"
        )


def _run(
    data_dir: Path, secrets_dir: Path, dest: Path, now: datetime, env_file: Path | None
) -> Result:
    if not data_dir.is_dir():
        raise BackupError(f"No existe la carpeta de datos ({data_dir})")
    _check_destination(data_dir, dest)
    (dest / snapshot.SNAPSHOTS_DIR).mkdir(parents=True, exist_ok=True)
    snapshot.clean_leftovers(dest, now)
    partial = snapshot.partial_path(dest, now)
    target = partial / snapshot.DATA_DIR
    target.mkdir(parents=True)
    try:
        copied = snapshot.copy_tree(data_dir, secrets_dir, target, snapshot.latest(dest))
        key = data_dir / vault.KEY_FILE
        sealed = key.is_file()
        if sealed:
            blob = vault.encrypt(_bundle(secrets_dir, env_file), key)
            (partial / snapshot.SECRETS_FILE).write_bytes(blob)
        snapshot.write_manifest(partial, now, copied)
    except Exception:
        snapshot.remove(partial)
        raise
    final = snapshot.publish(partial)
    (dest / "LEEME.txt").write_text(_README.format(dest=dest), encoding="utf-8")

    found = {snapshot.stamp_of(p): p for p in snapshot.snapshots(dest)}
    kept = retention.keep(found)
    doomed = [p for stamp, p in found.items() if stamp not in kept]
    for folder in doomed:
        snapshot.discard(folder)
    return Result(
        status="partial" if copied.skipped else "ok",
        snapshot=final,
        secrets=sealed,
        skipped=copied.skipped,
        files=len(copied.files),
        new_bytes=copied.new_bytes,
        removed=len(doomed),
    )


def run(
    data_dir: Path,
    secrets_dir: Path,
    dest: Path,
    now: datetime | None = None,
    *,
    env_file: Path | None = None,
) -> Result:
    """Write one snapshot of ``data_dir`` under ``dest`` and rotate the old ones."""
    now = now or datetime.now(UTC)
    try:
        result = _run(data_dir, secrets_dir, dest, now, env_file)
    except (BackupError, OSError, sqlite3.Error) as exc:
        message = str(exc) if isinstance(exc, BackupError) else f"{type(exc).__name__}: {exc}"
        if data_dir.is_dir():
            _write_status(data_dir, now, status="error", detail=message, secrets=False)
        if isinstance(exc, BackupError):
            raise
        raise BackupError(message) from exc
    detail = f"En uso, sin copiar: {', '.join(result.skipped[:5])}" if result.skipped else ""
    _write_status(
        data_dir,
        now,
        status=result.status,
        detail=detail,
        secrets=result.secrets,
        snapshot=str(result.snapshot),
    )
    return result


def restore(source: Path, target: Path, *, phrase: str | None = None) -> int:
    """Copy a snapshot into an empty folder, checking every file. Returns how many.

    With ``phrase`` the secrets come back too, in ``secrets/`` (the ``.env`` as ``studio.env``).
    """
    manifest = snapshot.read_manifest(source)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError(f"La carpeta de destino no está vacía: {target}")
    bundle = None
    if phrase is not None:  # first: a wrong phrase must not cost the whole copy
        sealed = source / snapshot.SECRETS_FILE
        if not sealed.is_file():
            raise BackupError("Esta copia no incluye las claves (se hizo sin frase de respaldo)")
        key = source / snapshot.DATA_DIR / vault.KEY_FILE
        bundle = vault.decrypt(sealed.read_bytes(), key, phrase)
    target.mkdir(parents=True, exist_ok=True)
    damaged = []
    for rel, info in manifest["files"].items():
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            good = snapshot.copy_file(source / snapshot.DATA_DIR / rel, dst)["sha256"]
        except OSError:
            good = None
        if good != info["sha256"]:
            dst.unlink(missing_ok=True)
            damaged.append(rel)
    if bundle is not None:
        with tarfile.open(fileobj=io.BytesIO(bundle)) as tar:
            tar.extractall(target, filter="data")
    if damaged:
        raise BackupError(
            f"{len(damaged)} archivos dañados no se restauraron: {', '.join(damaged[:10])}"
        )
    return len(manifest["files"])
