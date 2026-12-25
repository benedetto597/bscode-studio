"""Encryption of the secrets inside a backup.

The nightly task must encrypt without anybody typing, and a stolen disk must not reveal
anything. So the key file holds a public key (enough to encrypt) and the private key encrypted
with a phrase that only the owner knows (needed to restore). The file is safe to copy next to
the backup, and it has to be: without it the phrase opens nothing.

Sealing: ephemeral X25519 + HKDF-SHA256 + AES-256-GCM. Phrase: scrypt + AES-256-GCM.
"""

from __future__ import annotations

import base64
import hashlib
import os
import unicodedata
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from bscode_studio.backup.errors import BackupError
from bscode_studio.publish.token_store import load_json, save_json_atomic

KEY_FILE = "backup_key.json"
MIN_PHRASE = 12
MAGIC = b"BSCBK1\n"
_KEY_AAD = b"bscode-studio backup key v1"
_INFO = b"bscode-studio backup v1"
_NONCE, _PUBLIC = 12, 32
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**16, 8, 1  # 64 MB and about a second per guess


class VaultError(BackupError):
    """The secrets could not be encrypted or opened."""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _phrase_key(phrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    # The same accent can be typed as one or two code points, depending on the keyboard.
    normal = unicodedata.normalize("NFC", phrase).encode("utf-8")
    return hashlib.scrypt(normal, salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


def create_key(path: Path, phrase: str, *, n: int = SCRYPT_N) -> None:
    """Create the key file. Never replaces one: older backups would become unreadable."""
    if path.exists():
        raise VaultError(f"Ya hay una clave de respaldo en {path}; no se reemplaza")
    if len(phrase.strip()) < MIN_PHRASE:
        raise VaultError(f"La frase necesita al menos {MIN_PHRASE} caracteres")
    private = X25519PrivateKey.generate()
    salt, nonce = os.urandom(16), os.urandom(_NONCE)
    key = _phrase_key(phrase, salt, n, SCRYPT_R, SCRYPT_P)
    save_json_atomic(
        path,
        {
            "version": 1,
            "public_key": _b64(private.public_key().public_bytes_raw()),
            "kdf": {"name": "scrypt", "n": n, "r": SCRYPT_R, "p": SCRYPT_P, "salt": _b64(salt)},
            "nonce": _b64(nonce),
            "private_key": _b64(AESGCM(key).encrypt(nonce, private.private_bytes_raw(), _KEY_AAD)),
        },
    )


def _load(path: Path) -> dict:
    data = load_json(path)
    if not data or data.get("version") != 1:
        raise VaultError(f"No se puede leer la clave de respaldo ({path.name})")
    return data


def _shared_key(secret: bytes, ephemeral: bytes, recipient: bytes) -> bytes:
    kdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=ephemeral + recipient, info=_INFO)
    return kdf.derive(secret)


def encrypt(plaintext: bytes, key_path: Path) -> bytes:
    """Seal ``plaintext`` with the public key; nobody types anything."""
    try:
        recipient = base64.b64decode(_load(key_path)["public_key"], validate=True)
        public = X25519PublicKey.from_public_bytes(recipient)
    except (KeyError, TypeError, ValueError):
        raise VaultError(f"La clave de respaldo está dañada ({key_path.name})") from None
    ephemeral = X25519PrivateKey.generate()
    eph_public = ephemeral.public_key().public_bytes_raw()
    key = _shared_key(ephemeral.exchange(public), eph_public, recipient)
    nonce = os.urandom(_NONCE)
    return MAGIC + eph_public + nonce + AESGCM(key).encrypt(nonce, plaintext, MAGIC)


def decrypt(blob: bytes, key_path: Path, phrase: str) -> bytes:
    """Open what ``encrypt`` sealed, with the phrase chosen when the key was created."""
    data = _load(key_path)
    try:
        kdf = data["kdf"]
        key = _phrase_key(
            phrase, base64.b64decode(kdf["salt"]), int(kdf["n"]), int(kdf["r"]), int(kdf["p"])
        )
        nonce, sealed = base64.b64decode(data["nonce"]), base64.b64decode(data["private_key"])
        recipient = base64.b64decode(data["public_key"])
    except (KeyError, TypeError, ValueError):
        raise VaultError(f"La clave de respaldo está dañada ({key_path.name})") from None
    try:
        private = X25519PrivateKey.from_private_bytes(AESGCM(key).decrypt(nonce, sealed, _KEY_AAD))
    except InvalidTag:
        raise VaultError("La frase no es correcta") from None
    head = len(MAGIC)
    if not blob.startswith(MAGIC) or len(blob) < head + _PUBLIC + _NONCE + 16:
        raise VaultError("El archivo de claves cifradas está dañado")
    eph_public = blob[head : head + _PUBLIC]
    nonce = blob[head + _PUBLIC : head + _PUBLIC + _NONCE]
    try:
        secret = private.exchange(X25519PublicKey.from_public_bytes(eph_public))
        shared = _shared_key(secret, eph_public, recipient)
        return AESGCM(shared).decrypt(nonce, blob[head + _PUBLIC + _NONCE :], MAGIC)
    except (InvalidTag, ValueError):
        raise VaultError("El archivo de claves cifradas está dañado") from None
