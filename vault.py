"""Local API-key storage backed by Windows user-scoped data protection."""

import ctypes
import os
import re
import sqlite3
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path


_KEY_NAME = re.compile(r"[a-z][a-z0-9_.-]{0,79}")
_MAX_KEY_BYTES = 16_384
_NO_DPAPI_UI = 0x1


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi():
    if os.name != "nt":
        return None
    try:
        crypt = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        blob_pointer = ctypes.POINTER(_Blob)
        common = [blob_pointer, wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, blob_pointer]
        crypt.CryptProtectData.argtypes = [blob_pointer, wintypes.LPCWSTR, *common]
        crypt.CryptUnprotectData.argtypes = [blob_pointer, ctypes.POINTER(wintypes.LPWSTR), *common]
        crypt.CryptProtectData.restype = wintypes.BOOL
        crypt.CryptUnprotectData.restype = wintypes.BOOL
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        return crypt.CryptProtectData, crypt.CryptUnprotectData, kernel.LocalFree
    except (OSError, AttributeError):
        return None


class Vault:
    """Store only ciphertext on disk. Only internal provider code should call get()."""

    def __init__(self, path):
        self.path = Path(path)
        self._backend = _dpapi()

    @staticmethod
    def _name(name):
        if not isinstance(name, str) or not _KEY_NAME.fullmatch(name.lower()):
            raise ValueError("Key names must start with a letter and use up to 80 letters, digits, dots, underscores or hyphens.")
        return name.lower()

    def _require_backend(self):
        if self._backend is None:
            raise ValueError("Windows user data protection is unavailable for this vault.")

    @contextmanager
    def _connect(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path)
            try:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS vault_keys "
                        "(name TEXT PRIMARY KEY, ciphertext BLOB NOT NULL)"
                    )
                    yield connection
            finally:
                connection.close()
        except (OSError, sqlite3.Error) as exc:
            raise ValueError("The key vault could not access its local database.") from exc

    def _transform(self, name, value, *, decrypt=False):
        self._require_backend()
        protect, unprotect, free = self._backend
        operation = unprotect if decrypt else protect
        input_buffer = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
        # Bind the ciphertext to its record name so copying it to a different row fails.
        domain = ("esp32-coder.vault.v1:" + name).encode("ascii")
        entropy_buffer = (ctypes.c_ubyte * len(domain)).from_buffer_copy(domain)
        payload = _Blob(len(value), input_buffer)
        entropy = _Blob(len(domain), entropy_buffer)
        output = _Blob()
        try:
            if not operation(ctypes.byref(payload), None, ctypes.byref(entropy), None, None,
                             _NO_DPAPI_UI, ctypes.byref(output)) or not output.data:
                raise ValueError("Windows could not unlock this vault entry." if decrypt
                                 else "Windows could not protect this vault entry.")
            if decrypt:
                try:
                    return ctypes.string_at(output.data, output.size).decode("utf-8")
                except UnicodeError as exc:
                    raise ValueError("The vault entry could not be decoded.") from exc
            return ctypes.string_at(output.data, output.size)
        finally:
            ctypes.memset(input_buffer, 0, len(value))
            if output.data:
                if decrypt:
                    ctypes.memset(output.data, 0, output.size)
                free(output.data)

    @staticmethod
    def _status(connection):
        rows = connection.execute("SELECT name FROM vault_keys ORDER BY name")
        return {"available": True, "names": [row[0] for row in rows]}

    def status(self):
        if self._backend is None:
            return {"available": False, "names": []}
        with self._connect() as connection:
            return self._status(connection)

    def get(self, name):
        name = self._name(name)
        self._require_backend()
        with self._connect() as connection:
            row = connection.execute("SELECT ciphertext FROM vault_keys WHERE name = ?", (name,)).fetchone()
        return self._transform(name, row[0], decrypt=True) if row else None

    def set(self, name, value):
        name = self._name(name)
        if not isinstance(value, str) or not value.strip() or len(value) > _MAX_KEY_BYTES:
            raise ValueError("Enter a non-empty key no larger than 16 KB.")
        try:
            plaintext = value.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("The key must be valid UTF-8 text.") from exc
        if len(plaintext) > _MAX_KEY_BYTES:
            raise ValueError("Enter a key no larger than 16 KB.")
        ciphertext = self._transform(name, plaintext)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO vault_keys (name, ciphertext) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET ciphertext = excluded.ciphertext",
                (name, ciphertext),
            )
            return self._status(connection)

    def remove(self, name):
        name = self._name(name)
        self._require_backend()
        with self._connect() as connection:
            connection.execute("DELETE FROM vault_keys WHERE name = ?", (name,))
            return self._status(connection)
