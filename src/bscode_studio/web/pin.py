"""Optional panel PIN: scrypt verification, HMAC session cookies, and global backoff.

PIN values, HMAC keys, and cookie tokens are never logged.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from bscode_studio.publish.token_store import save_json_atomic

PIN_FILE = "panel_pin.json"
COOKIE = "bscode_panel"
MIN_LENGTH = 6
MAX_LENGTH = 64
SESSION_SECONDS = 90 * 24 * 3600

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32

MAX_FAILURES = 5
BASE_LOCKOUT_SECONDS = 60
MAX_LOCKOUT_SECONDS = 900


class PinBlockedError(Exception):
    """Raised when consecutive failed PIN attempts trigger a temporary lockout."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"PIN unlock blocked for {retry_after}s")
        self.retry_after = retry_after


@dataclass(frozen=True)
class _PinRecord:
    salt: bytes
    digest: bytes
    key: bytes


def _hash_pin(pin: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        pin.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
    )


def _sign(key: bytes, expiry_text: str) -> bytes:
    return hmac.new(key, expiry_text.encode("ascii"), hashlib.sha256).digest()


def _make_cookie(key: bytes, expiry: int) -> str:
    expiry_text = str(expiry)
    return f"{expiry_text}.{_sign(key, expiry_text).hex()}"


def set_pin(secrets_dir: Path, pin: str) -> None:
    """Validate and atomically store a hashed PIN and fresh session signing key."""
    if len(pin) < MIN_LENGTH:
        raise ValueError(f"El PIN debe tener al menos {MIN_LENGTH} caracteres.")
    if len(pin) > MAX_LENGTH:
        raise ValueError(f"El PIN puede tener como máximo {MAX_LENGTH} caracteres.")
    secrets_dir = Path(secrets_dir)
    secrets_dir.mkdir(parents=True, exist_ok=True)
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _hash_pin(pin, salt)
    key = secrets.token_bytes(KEY_BYTES)
    save_json_atomic(
        secrets_dir / PIN_FILE,
        {
            "version": 1,
            "salt": salt.hex(),
            "hash": digest.hex(),
            "key": key.hex(),
        },
    )


def clear_pin(secrets_dir: Path) -> bool:
    """Remove the PIN file if present. Returns True if a file was removed."""
    path = Path(secrets_dir) / PIN_FILE
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


class PinGate:
    """Stateful PIN verifier and cookie validator backed by ``panel_pin.json``."""

    def __init__(self, secrets_dir: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(secrets_dir) / PIN_FILE
        self.clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._blocked_until = 0.0

    def _load(self) -> tuple[bool, _PinRecord | None]:
        """Return ``(enabled, record)``; a damaged or unreadable file fails closed."""
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False, None
        except (OSError, UnicodeDecodeError):
            return True, None
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") != 1:
                return True, None
            salt = bytes.fromhex(data["salt"])
            digest = bytes.fromhex(data["hash"])
            key = bytes.fromhex(data["key"])
        except (ValueError, KeyError, TypeError):
            return True, None
        if not salt or not digest or len(key) < KEY_BYTES:
            return True, None
        return True, _PinRecord(salt=salt, digest=digest, key=key)

    def _valid_with_record(self, cookie: str | None, rec: _PinRecord | None) -> bool:
        if rec is None or not cookie or not isinstance(cookie, str):
            return False
        exp_str, sep, sig_hex = cookie.partition(".")
        if not sep or "." in sig_hex or not exp_str or not sig_hex:
            return False
        if not exp_str.isascii() or not exp_str.isdigit():
            return False
        try:
            expiry = int(exp_str)
        except ValueError:
            return False
        if expiry <= self.clock():
            return False
        try:
            got = sig_hex.encode("ascii")
        except UnicodeEncodeError:
            return False
        expected = _sign(rec.key, exp_str).hex().encode("ascii")
        return hmac.compare_digest(got, expected)

    def enabled(self) -> bool:
        """True whenever the PIN file exists (even if corrupted)."""
        return self._load()[0]

    def state(self, cookie: str | None) -> tuple[bool, bool]:
        """Return ``(enabled, locked)`` using a single file read and HMAC check."""
        enabled, rec = self._load()
        if not enabled:
            return False, False
        return True, not self._valid_with_record(cookie, rec)

    def valid(self, cookie: str | None) -> bool:
        """True if the PIN is enabled and ``cookie`` carries a live, valid signature."""
        enabled, rec = self._load()
        if not enabled:
            return False
        return self._valid_with_record(cookie, rec)

    def try_unlock(self, pin: str) -> str | None:
        """Verify ``pin`` and return a fresh cookie value, or None on mismatch.

        Raises ``PinBlockedError`` with remaining seconds while globally rate-limited.
        """
        with self._lock:
            now = float(self.clock())
            if now < self._blocked_until:
                remaining = max(1, math.ceil(self._blocked_until - now))
                raise PinBlockedError(remaining)
            enabled, rec = self._load()
            if not enabled:
                return None
            matched = False
            if rec is not None and isinstance(pin, str) and MIN_LENGTH <= len(pin) <= MAX_LENGTH:
                candidate = _hash_pin(pin, rec.salt)
                matched = hmac.compare_digest(candidate, rec.digest)
            if matched and rec is not None:
                self._failures = 0
                self._blocked_until = 0.0
                return _make_cookie(rec.key, int(now) + SESSION_SECONDS)
            self._failures += 1
            if self._failures >= MAX_FAILURES:
                exponent = min(self._failures - MAX_FAILURES, 10)
                wait = min(BASE_LOCKOUT_SECONDS * (2**exponent), MAX_LOCKOUT_SECONDS)
                self._blocked_until = now + wait
            return None
