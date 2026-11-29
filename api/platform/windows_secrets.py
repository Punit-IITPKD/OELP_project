"""Bind Windows provisioning bundles to the current Windows logon using DPAPI."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from .provisioning import ProvisioningError

DPAPI_HEADER = b"OELP-DPAPI-1\x00"


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _crypt(payload: bytes, *, protect: bool) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel32.LocalFree.restype = ctypes.c_void_p
    operation = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    operation.argtypes = (
        ctypes.POINTER(_Blob), ctypes.c_wchar_p if protect else ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
    )
    operation.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(payload)
    source = _Blob(len(payload), ctypes.addressof(buffer))
    output = _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN. Omit LOCAL_MACHINE so only this user can unwrap it.
    try:
        if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
            raise ProvisioningError("WINDOWS_PRIVATE_BUNDLE_DPAPI_FAILED")
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            kernel32.LocalFree(output.data)


def seal(payload: bytes) -> bytes:
    return DPAPI_HEADER + _crypt(payload, protect=True)


def unseal(payload: bytes) -> bytes:
    if not payload.startswith(DPAPI_HEADER):
        raise ProvisioningError("WINDOWS_PRIVATE_BUNDLE_DPAPI_REQUIRED")
    return _crypt(payload[len(DPAPI_HEADER):], protect=False)
