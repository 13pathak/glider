"""One secret in Windows Credential Manager, encrypted by Windows for the
signed-in account and kept on this PC. The tray keeps the Gemini key the same
way (clients/windows/src/win/credential.rs); the bytes are UTF-16, as there."""

from __future__ import annotations

import ctypes
import sys

_GENERIC, _LOCAL_MACHINE, _NOT_FOUND = 1, 2, 1168


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TargetName", ctypes.c_wchar_p),
        ("Comment", ctypes.c_wchar_p),
        ("LastWritten", ctypes.c_uint32 * 2),
        ("CredentialBlobSize", ctypes.c_uint32),
        ("CredentialBlob", ctypes.c_void_p),
        ("Persist", ctypes.c_uint32),
        ("AttributeCount", ctypes.c_uint32),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p),
        ("UserName", ctypes.c_wchar_p),
    ]


def available() -> bool:
    return sys.platform == "win32"


def _api():
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredReadW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.POINTER(_Credential)),
    ]
    api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), ctypes.c_uint32]
    api.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def _failed(what: str) -> OSError:
    return OSError(f"could not {what} Windows Credential Manager (Windows error {ctypes.get_last_error()})")


def read(target: str) -> str | None:
    api, found = _api(), ctypes.POINTER(_Credential)()
    if not api.CredReadW(target, _GENERIC, 0, ctypes.byref(found)):
        if ctypes.get_last_error() == _NOT_FOUND:
            return None
        raise _failed("read from")
    try:
        c = found.contents
        blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlob else b""
        return blob.decode("utf-16-le", errors="replace") or None
    finally:
        api.CredFree(found)


def write(target: str, secret: str) -> None:
    blob = secret.encode("utf-16-le")
    buf = ctypes.create_string_buffer(blob, len(blob))
    c = _Credential(
        Type=_GENERIC,
        TargetName=target,
        UserName="Glider",
        CredentialBlobSize=len(blob),
        CredentialBlob=ctypes.cast(buf, ctypes.c_void_p),
        Persist=_LOCAL_MACHINE,
    )
    if not _api().CredWriteW(ctypes.byref(c), 0):
        raise _failed("save in")


def delete(target: str) -> None:
    if not _api().CredDeleteW(target, _GENERIC, 0) and ctypes.get_last_error() != _NOT_FOUND:
        raise _failed("delete from")
