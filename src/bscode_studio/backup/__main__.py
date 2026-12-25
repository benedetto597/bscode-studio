"""``python -m bscode_studio.backup run|key|restore`` (runs without a console, too)."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from bscode_studio import backup
from bscode_studio.backup import snapshot, vault
from bscode_studio.config import Settings

log = logging.getLogger("bscode_studio.backup")


def _log_to_file(settings: Settings) -> logging.Handler:
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        settings.logs_dir / "backup.log", maxBytes=512 * 1024, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return handler


def _run(settings: Settings, args: argparse.Namespace) -> int:
    if not settings.data_dir.is_dir():
        raise backup.BackupError(f"No existe la carpeta de datos ({settings.data_dir})")
    handler = _log_to_file(settings)
    try:
        r = backup.run(settings.data_dir, settings.secrets_dir, args.to, env_file=args.env_file)
        text = (
            f"{r.status}: {r.snapshot.name}, {r.files} files, {r.new_bytes / 1e6:.1f} MB new, "
            f"{r.removed} old removed, secrets {'encrypted' if r.secrets else 'NOT included'}"
        )
        log.info(text)
        print(text)
        if not r.secrets:
            print("Faltan las claves: ejecuta «python -m bscode_studio.backup key» una vez.")
        return 0 if r.status == "ok" else 1
    except Exception as exc:
        log.error("error: %s", exc if isinstance(exc, backup.BackupError) else type(exc).__name__)
        raise
    finally:
        log.removeHandler(handler)
        handler.close()


def _key(settings: Settings, _args: argparse.Namespace) -> int:
    path = settings.data_dir / vault.KEY_FILE
    if path.exists():
        raise backup.BackupError("Ya hay una frase de respaldo; no se reemplaza")
    print(
        "Elige una frase larga y guárdala fuera de este PC (por ejemplo, en tu gestor de\n"
        "contraseñas). Sin ella no se recuperan las claves, y nadie puede cambiarla por ti."
    )
    phrase = getpass.getpass("Frase (no se ve al escribir): ")
    if phrase != getpass.getpass("Repítela: "):
        raise backup.BackupError("Las dos frases no coinciden; no se guardó nada")
    vault.create_key(path, phrase)
    print("Listo. El próximo respaldo incluirá las claves cifradas.")
    return 0


def _restore(_settings: Settings, args: argparse.Namespace) -> int:
    source = args.source
    if not (source / snapshot.MANIFEST).is_file():
        source = snapshot.latest(source)
        if source is None:
            raise backup.BackupError(f"No hay copias en {args.source}")
    phrase = None if args.no_secrets else getpass.getpass("Frase del respaldo: ")
    count = backup.restore(source, args.to, phrase=phrase)
    print(f"{count} archivos de {source.name} restaurados y comprobados en {args.to}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bscode_studio.backup", description=backup.__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="back up the data folder now")
    p.add_argument("--to", type=Path, required=True, help="folder on another disk")
    p.add_argument("--env-file", type=Path, default=Path(".env"), help="encrypted with the secrets")
    p.set_defaults(action=_run)
    p = sub.add_parser("key", help="choose the phrase that protects the secrets (once)")
    p.set_defaults(action=_key)
    p = sub.add_parser("restore", help="restore into an empty folder")
    p.add_argument("--from", dest="source", type=Path, required=True, help="backup or snapshot")
    p.add_argument("--to", type=Path, required=True)
    p.add_argument("--no-secrets", action="store_true")
    p.set_defaults(action=_restore)
    args = parser.parse_args(argv)
    try:
        return args.action(Settings(), args)
    except backup.BackupError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
