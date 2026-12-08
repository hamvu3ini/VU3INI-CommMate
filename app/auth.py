"""
auth.py - Master-password management.

* The password is never stored; only an Argon2id hash (argon2-cffi).
* Failed attempts trigger an escalating lock-out that survives restarts.
* "Reset application" (for a forgotten password) deliberately wipes the
  WhatsApp session too, so a reset can never be used to bypass the lock.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from config import AUTH_FILE, PAIRED_FLAG, SESSION_DIR, atomic_write_text

MIN_LENGTH = 8
FREE_ATTEMPTS = 5          # attempts before lock-out starts
BASE_LOCK_SECONDS = 30     # doubles on every further failure
MAX_LOCK_SECONDS = 15 * 60


class AuthError(Exception):
    pass


def password_problems(password: str) -> list[str]:
    """Return a list of human-readable weaknesses (empty list = acceptable)."""
    problems = []
    if len(password) < MIN_LENGTH:
        problems.append(f"at least {MIN_LENGTH} characters")
    if not any(c.isalpha() for c in password):
        problems.append("at least one letter")
    if not any(c.isdigit() for c in password):
        problems.append("at least one number")
    if password.strip() != password:
        problems.append("no leading or trailing spaces")
    return problems


class AuthManager:
    def __init__(self, path: Path = AUTH_FILE):
        self._path = path
        self._lock = threading.Lock()
        # Argon2id, OWASP-recommended parameters (≈50 ms on a modern PC).
        self._ph = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=2)

    # ------------------------------------------------------------------ storage
    def _read(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        atomic_write_text(self._path, json.dumps(data, indent=2))

    # ------------------------------------------------------------------ queries
    def is_initialized(self) -> bool:
        return bool(self._read().get("hash"))

    def lockout_remaining(self) -> int:
        """Seconds the user still has to wait before another attempt."""
        until = float(self._read().get("locked_until", 0))
        return max(0, int(round(until - time.time())))

    # ------------------------------------------------------------------ actions
    def set_initial_password(self, password: str) -> None:
        with self._lock:
            if self.is_initialized():
                raise AuthError("A master password already exists.")
            problems = password_problems(password)
            if problems:
                raise AuthError("Password needs " + ", ".join(problems) + ".")
            self._write({"hash": self._ph.hash(password), "failed": 0,
                         "locked_until": 0, "created": time.time()})

    def verify(self, password: str) -> bool:
        with self._lock:
            data = self._read()
            if not data.get("hash"):
                raise AuthError("No master password has been set.")
            wait = self.lockout_remaining()
            if wait:
                raise AuthError(f"Too many failed attempts. Try again in {wait} s.")
            try:
                self._ph.verify(data["hash"], password)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                failed = int(data.get("failed", 0)) + 1
                data["failed"] = failed
                if failed >= FREE_ATTEMPTS:
                    lock = min(MAX_LOCK_SECONDS,
                               BASE_LOCK_SECONDS * 2 ** (failed - FREE_ATTEMPTS))
                    data["locked_until"] = time.time() + lock
                self._write(data)
                return False
            # success
            if self._ph.check_needs_rehash(data["hash"]):
                data["hash"] = self._ph.hash(password)
            data["failed"] = 0
            data["locked_until"] = 0
            data["last_login"] = time.time()
            self._write(data)
            return True

    def change_password(self, current: str, new: str) -> None:
        if not self.verify(current):
            raise AuthError("Current password is incorrect.")
        problems = password_problems(new)
        if problems:
            raise AuthError("New password needs " + ", ".join(problems) + ".")
        with self._lock:
            data = self._read()
            data["hash"] = self._ph.hash(new)
            data["changed"] = time.time()
            self._write(data)

    def reset_application(self) -> None:
        """Forgotten password: remove the hash AND the linked WhatsApp session."""
        with self._lock:
            for p in (self._path, PAIRED_FLAG):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
            shutil.rmtree(SESSION_DIR, ignore_errors=True)
