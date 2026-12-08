"""
secrets_store.py - Keep mail-server passwords and sign-in tokens out of plain text.

Windows: encrypted with DPAPI (CryptProtectData) for the current Windows user;
         the encrypted blob is stored in the account file.
macOS:   stored in the user's login Keychain (via the keyring library);
         the account file only holds a reference ("keychain:<name>").
Other:   (development only) nothing is written to disk; store() raises and the
         caller keeps the secret in memory until the app closes.

Tokens returned by store() are what the caller saves; load() and delete()
take the same token.
"""
from __future__ import annotations

import base64
import ctypes
import os
import sys

ENTROPY = b"VU3INI-CommMate/email/v1"
SERVICE = "VU3INI CommMate"


class SecretStoreError(Exception):
    pass


IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def backend_name() -> str:
    if IS_WINDOWS:
        return "Windows data protection (DPAPI)"
    if IS_MAC:
        return "macOS Keychain"
    return "none (kept in memory only)"


def available() -> bool:
    return IS_WINDOWS or (IS_MAC and _keyring() is not None)


# ---------------------------------------------------------------- Windows DPAPI
if IS_WINDOWS:  # pragma: no cover - exercised on Windows only
    from ctypes import wintypes

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_BLOB), wintypes.LPCWSTR,
                                          ctypes.POINTER(_BLOB), ctypes.c_void_p,
                                          ctypes.c_void_p, wintypes.DWORD,
                                          ctypes.POINTER(_BLOB)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_BLOB), ctypes.c_void_p,
                                            ctypes.POINTER(_BLOB), ctypes.c_void_p,
                                            ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.POINTER(_BLOB)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _UI_FORBIDDEN = 0x01

    def _blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _take(out) -> bytes:
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))

    def _dpapi_protect(raw: bytes) -> bytes:
        inp, _k1 = _blob(raw)
        ent, _k2 = _blob(ENTROPY)
        out = _BLOB()
        if not _crypt32.CryptProtectData(ctypes.byref(inp), "CommMate", ctypes.byref(ent),
                                         None, None, _UI_FORBIDDEN, ctypes.byref(out)):
            raise SecretStoreError(f"CryptProtectData failed ({ctypes.get_last_error()})")
        return _take(out)

    def _dpapi_unprotect(blob: bytes) -> bytes:
        inp, _k1 = _blob(blob)
        ent, _k2 = _blob(ENTROPY)
        out = _BLOB()
        if not _crypt32.CryptUnprotectData(ctypes.byref(inp), None, ctypes.byref(ent),
                                           None, None, _UI_FORBIDDEN, ctypes.byref(out)):
            raise SecretStoreError("The saved password cannot be decrypted on this "
                                   "Windows account. Enter it again.")
        return _take(out)


# ---------------------------------------------------------------- macOS Keychain
_KR = None


def _keyring():
    """The keyring module with the macOS backend, or None."""
    global _KR
    if _KR is None and IS_MAC:
        try:
            import keyring
            from keyring.backends import macOS
            keyring.set_keyring(macOS.Keyring())
            _KR = keyring
        except Exception:  # noqa: BLE001 - any import/backend problem = not available
            _KR = False
    return _KR or None


def _kc_name(name: str) -> str:
    safe = "".join(c for c in name if c.isprintable() and c not in "\r\n")[:200]
    if not safe:
        raise SecretStoreError("Invalid secret name.")
    return safe


# ---------------------------------------------------------------- public API
def store(name: str, secret: str) -> str:
    """Save a secret. Returns the token to keep in the account file."""
    if IS_WINDOWS:
        return "dpapi:" + base64.b64encode(_dpapi_protect(secret.encode("utf-8"))).decode("ascii")
    kr = _keyring()
    if kr is not None:
        key = _kc_name(name)
        try:
            kr.set_password(SERVICE, key, secret)
        except Exception as exc:  # noqa: BLE001 - keyring raises backend-specific errors
            raise SecretStoreError(f"The Keychain refused to save the password ({exc.__class__.__name__}).") from exc
        return "keychain:" + key
    raise SecretStoreError("Secure password storage is not available on this system.")


def load(token: str) -> str:
    if not token:
        raise SecretStoreError("Nothing saved.")
    if token.startswith("keychain:"):
        kr = _keyring()
        if kr is None:
            raise SecretStoreError("The macOS Keychain is not available.")
        try:
            value = kr.get_password(SERVICE, token[len("keychain:"):])
        except Exception as exc:  # noqa: BLE001
            raise SecretStoreError("The Keychain could not be read. Enter the password again.") from exc
        if value is None:
            raise SecretStoreError("The saved password is no longer in the Keychain.")
        return value
    blob = token[len("dpapi:"):] if token.startswith("dpapi:") else token   # old files: bare blob
    if not IS_WINDOWS:
        raise SecretStoreError("This password was saved on Windows. Enter it again.")
    try:
        raw = base64.b64decode(blob.encode("ascii"), validate=True)
    except (ValueError, UnicodeError) as exc:
        raise SecretStoreError("Saved password is damaged. Enter it again.") from exc
    return _dpapi_unprotect(raw).decode("utf-8")


def delete(token: str) -> None:
    """Remove a secret (Keychain item); DPAPI blobs vanish with the file entry."""
    if token and token.startswith("keychain:"):
        kr = _keyring()
        if kr is not None:
            try:
                kr.delete_password(SERVICE, token[len("keychain:"):])
            except Exception:  # noqa: BLE001 - already gone is fine
                pass


# Backwards-compatible names used by older code and tests
def protect(secret: str) -> str:
    return store("legacy", secret)


def unprotect(stored: str) -> str:
    return load(stored)
