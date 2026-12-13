from __future__ import annotations

import base64
import ctypes
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, cast

winreg = __import__("winreg") if sys.platform == "win32" else None
_REGISTRY_PATH = r"Software\SurveyController\SecureStore"
_win_error = cast(Any, getattr(ctypes, "WinError", OSError))


def _windows_dlls() -> Any:
    return cast(Any, ctypes).windll


@dataclass(frozen=True)
class SecretReadResult:
    value: str = ""
    exists: bool = False
    status: str = "not_found"
    error: str = ""


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _dpapi_transform(data: bytes, func_name: str) -> bytes:
    if not data:
        return b""
    in_buffer = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), ctypes.cast(in_buffer, ctypes.POINTER(ctypes.c_byte)))
    out_blob = _DATA_BLOB()
    dlls = _windows_dlls()
    if not getattr(dlls.crypt32, func_name)(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    ):
        raise _win_error()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        dlls.kernel32.LocalFree(out_blob.pbData)


def _crypt_protect_data(data: bytes) -> bytes:
    return _dpapi_transform(data, "CryptProtectData")


def _crypt_unprotect_data(data: bytes) -> bytes:
    return _dpapi_transform(data, "CryptUnprotectData")


def _read_secret_windows(name: str) -> SecretReadResult:
    if winreg is None:
        return SecretReadResult(status="unsupported")
    reg = cast(Any, winreg)
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, _REGISTRY_PATH) as reg_key:
            encoded, _ = reg.QueryValueEx(reg_key, name)
    except FileNotFoundError:
        return SecretReadResult(status="not_found")
    except Exception as exc:
        return SecretReadResult(status="open_failed", error=str(exc))
    if not (encoded_text := str(encoded or "").strip()):
        return SecretReadResult(exists=True, status="not_found")
    try:
        value = _crypt_unprotect_data(base64.b64decode(encoded_text)).decode("utf-8")
    except Exception as exc:
        return SecretReadResult(exists=True, status="backend_error", error=str(exc))
    return SecretReadResult(value=value, exists=True, status="ok")


def _set_secret_windows(name: str, value: str) -> None:
    if winreg is None:
        raise RuntimeError("unsupported")
    reg = cast(Any, winreg)
    encoded = base64.b64encode(_crypt_protect_data(str(value).encode("utf-8"))).decode("ascii")
    reg_key = reg.CreateKeyEx(reg.HKEY_CURRENT_USER, _REGISTRY_PATH, 0, reg.KEY_WRITE)
    try:
        reg.SetValueEx(reg_key, name, 0, reg.REG_SZ, encoded)
    finally:
        reg.CloseKey(reg_key)


def _delete_secret_windows(name: str) -> None:
    if winreg is None:
        raise RuntimeError("unsupported")
    reg = cast(Any, winreg)
    with reg.OpenKey(reg.HKEY_CURRENT_USER, _REGISTRY_PATH, 0, reg.KEY_SET_VALUE) as reg_key:
        reg.DeleteValue(reg_key, name)


def set_secret(key: str, value: str | None) -> None:
    if not (name := str(key or "").strip()):
        return
    if value is None or value == "":
        delete_secret(name)
        return
    try:
        if sys.platform == "win32":
            _set_secret_windows(name, str(value))
    except Exception as exc:
        logging.warning("安全存储写入失败：key=%s status=backend_error error=%s", name, exc)


def read_secret(key: str) -> SecretReadResult:
    if not (name := str(key or "").strip()):
        return SecretReadResult(status="invalid_key")
    return (
        _read_secret_windows(name)
        if sys.platform == "win32"
        else SecretReadResult(status="unsupported")
    )


def delete_secret(key: str) -> None:
    if not (name := str(key or "").strip()):
        return
    try:
        if sys.platform == "win32":
            _delete_secret_windows(name)
    except FileNotFoundError:
        return
    except Exception as exc:
        logging.warning("安全存储删除失败：key=%s status=backend_error error=%s", name, exc)
