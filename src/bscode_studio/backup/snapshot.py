"""Snapshots of the data folder: one folder per backup, unchanged files as hard links.

Every snapshot looks complete, so restoring is copying a folder and removing an old one never
affects the others. The list of what to leave out is short on purpose: new kinds of data are
backed up without anybody remembering to add them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bscode_studio.backup.errors import BackupError

log = logging.getLogger(__name__)

# Top-level folders that can be rebuilt, are copies already, or (secrets) travel encrypted.
EXCLUDED = frozenset({"ms-playwright", "backups", "tmp", "logs", "secrets"})
DATA_DIR = "data"
MANIFEST = "manifest.json"
SECRETS_FILE = "secrets.enc"
SNAPSHOTS_DIR = "snapshots"
STAMP = "%Y%m%d-%H%M%S"  # UTC
_NAME = re.compile(r"^\d{8}-\d{6}$")
_PARTIAL = ".partial-"
STALE_AFTER = timedelta(hours=12)
SQLITE_MAGIC = b"SQLite format 3\x00"
_SIDECARS = ("-wal", "-shm", "-journal")
_CHUNK = 1024 * 1024


@dataclass
class Copied:
    files: dict[str, dict] = field(default_factory=dict)  # relative path -> size, mtime_ns, sha256
    skipped: list[str] = field(default_factory=list)
    new_bytes: int = 0


def is_sqlite(path: Path) -> bool:
    with path.open("rb") as fh:
        return fh.read(len(SQLITE_MAGIC)) == SQLITE_MAGIC


def file_hash(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def copy_file(src: Path, dst: Path) -> dict:
    """Copy ``src`` and describe it. Copies again if it changed while it was being read."""
    for _ in range(3):
        before = src.stat()
        digest = hashlib.sha256()
        with src.open("rb") as fin, dst.open("wb") as fout:
            while chunk := fin.read(_CHUNK):
                digest.update(chunk)
                fout.write(chunk)
        after = src.stat()
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
            break
    os.utime(dst, ns=(after.st_atime_ns, after.st_mtime_ns))
    return {"size": after.st_size, "mtime_ns": after.st_mtime_ns, "sha256": digest.hexdigest()}


def copy_sqlite(src: Path, dst: Path) -> dict:
    """Consistent copy of a live database, with what still waits in its ``-wal``."""
    try:
        source = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
        target = sqlite3.connect(dst)
        try:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")  # one file, nothing beside it
            verdict = target.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            target.close()
            source.close()
    except sqlite3.Error as exc:
        raise BackupError(f"No se pudo copiar la base {src.name}: {exc}") from exc
    if verdict != "ok":
        raise BackupError(f"La base {src.name} está dañada: no se guarda esta copia")
    return {
        "size": dst.stat().st_size,
        "mtime_ns": src.stat().st_mtime_ns,
        "sha256": file_hash(dst),
        "sqlite": True,
    }


def _sources(root: Path, secrets_dir: Path):
    secrets = secrets_dir.resolve()
    for folder, dirs, names in os.walk(root):
        base = Path(folder)
        top = base == root
        dirs[:] = sorted(
            d for d in dirs if not (top and d in EXCLUDED) and (base / d).resolve() != secrets
        )
        present = set(names)
        for name in sorted(names):
            if any(name.endswith(s) and name.removesuffix(s) in present for s in _SIDECARS):
                continue
            yield base / name


def _reusable(src: Path, old: dict | None, old_path: Path) -> bool:
    """The previous copy is of this same file and is still intact on the backup disk."""
    if old is None or old.get("sqlite"):
        return False
    now = src.stat()
    if (now.st_size, now.st_mtime_ns) != (old.get("size"), old.get("mtime_ns")):
        return False
    try:
        return file_hash(old_path) == old.get("sha256")
    except OSError:
        return False


def copy_tree(data_dir: Path, secrets_dir: Path, target: Path, previous: Path | None) -> Copied:
    """Copy the data folder into ``target``, linking what did not change since ``previous``."""
    old_files = read_manifest(previous)["files"] if previous else {}
    done = Copied()
    for src in _sources(data_dir, secrets_dir):
        rel = src.relative_to(data_dir).as_posix()
        dst = target / rel
        try:
            if previous and _reusable(src, old_files.get(rel), previous / DATA_DIR / rel):
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(previous / DATA_DIR / rel, dst)
                    done.files[rel] = old_files[rel]
                    continue
                except OSError:  # a disk without hard links: a plain copy is fine
                    pass
            sqlite = is_sqlite(src)
            dst.parent.mkdir(parents=True, exist_ok=True)
            info = copy_sqlite(src, dst) if sqlite else copy_file(src, dst)
        except FileNotFoundError:
            if not src.exists() or not dst.exists():  # deleted while the backup ran
                dst.unlink(missing_ok=True)
                continue
            raise
        except PermissionError:
            log.warning("backup: %s is in use and was skipped", rel)
            dst.unlink(missing_ok=True)
            done.skipped.append(rel)
            continue
        done.files[rel] = info
        done.new_bytes += info["size"]
    return done


# --- snapshots on the backup disk ----------------------------------------------------------


def write_manifest(folder: Path, now: datetime, copied: Copied) -> None:
    payload = {
        "version": 1,
        "created_at": now.isoformat(),
        "skipped": copied.skipped,
        "files": copied.files,
    }
    (folder / MANIFEST).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def read_manifest(folder: Path) -> dict:
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        if isinstance(data["files"], dict):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise BackupError(f"No se puede leer la lista de archivos de {folder.name}")


def stamp_of(folder: Path) -> datetime:
    return datetime.strptime(folder.name.removeprefix(_PARTIAL), STAMP).replace(tzinfo=UTC)


def snapshots(dest: Path) -> list[Path]:
    """Complete snapshots, oldest first. Anything else in the folder is not ours."""
    root = dest / SNAPSHOTS_DIR
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if _NAME.match(p.name) and (p / MANIFEST).is_file())


def latest(dest: Path) -> Path | None:
    found = snapshots(dest)
    return found[-1] if found else None


def partial_path(dest: Path, now: datetime) -> Path:
    return dest / SNAPSHOTS_DIR / f"{_PARTIAL}{now.astimezone(UTC).strftime(STAMP)}"


def _patiently(action, *args) -> None:
    """Windows refuses for a moment to move what an antivirus is reading."""
    for wait in (0.2, 0.5, 1, 2, 4):
        try:
            action(*args)
            return
        except PermissionError:
            time.sleep(wait)
    action(*args)


def publish(partial: Path) -> Path:
    """Give a finished snapshot its final name: from here on it counts."""
    final = partial.with_name(partial.name.removeprefix(_PARTIAL))
    _patiently(os.rename, partial, final)
    return final


def remove(folder: Path) -> None:
    def writable(func, path, _exc) -> None:
        os.chmod(path, stat.S_IWRITE)
        func(path)

    shutil.rmtree(folder, onexc=writable)


def discard(folder: Path) -> None:
    """Remove a snapshot; if this is cut short, the next run finishes the job."""
    doomed = folder.with_name(f"{_PARTIAL}{folder.name}")
    _patiently(os.rename, folder, doomed)
    remove(doomed)


def clean_leftovers(dest: Path, now: datetime) -> None:
    for folder in (dest / SNAPSHOTS_DIR).glob(f"{_PARTIAL}*"):
        try:
            stale = now - stamp_of(folder) > STALE_AFTER
        except ValueError:
            continue
        if stale:
            remove(folder)
