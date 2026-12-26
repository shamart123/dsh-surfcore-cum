"""本机密钥保护：用 Windows DPAPI 加密模型 API Key。

密文绑定当前 Windows 用户账户（同一台机器、另一个账户无法解开），
以 “dpapi:v1:” + base64 存进 SQLite；数据库里不再保存明文 Key。
DPAPI 只保护静态数据，无法防御以当前用户身份运行的恶意程序。
"""
from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes

PREFIX = "dpapi:v1:"
_ENTROPY = b"chunfeng-m5:model-api-key:v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class SecretStoreError(RuntimeError):
    """密钥无法安全保存或解密。"""


if sys.platform == "win32":
    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p


def _blob_pair(data: bytes) -> tuple[ctypes.Array, "_DATA_BLOB"]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(
        len(data),
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
    )
    return buf, blob


def _blob_bytes(blob: "_DATA_BLOB") -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        if blob.pbData:
            _kernel32.LocalFree(ctypes.cast(blob.pbData, ctypes.c_void_p))


def _protect_bytes(data: bytes) -> bytes:
    if sys.platform != "win32":
        raise SecretStoreError("当前系统不支持 Windows DPAPI，无法安全保存模型密钥")
    entropy_buf, entropy = _blob_pair(_ENTROPY)
    in_buf, in_blob = _blob_pair(data)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "chunfeng model api key",
        ctypes.byref(entropy),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    # 显式保留缓冲区引用到调用完成之后
    del entropy_buf, in_buf
    if not ok:
        raise SecretStoreError(f"DPAPI 加密失败（错误码 {ctypes.get_last_error()}）")
    return _blob_bytes(out_blob)


def _unprotect_bytes(data: bytes) -> bytes:
    if sys.platform != "win32":
        raise SecretStoreError("当前系统不支持 Windows DPAPI，无法解密模型密钥")
    entropy_buf, entropy = _blob_pair(_ENTROPY)
    in_buf, in_blob = _blob_pair(data)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(entropy),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    del entropy_buf, in_buf
    if not ok:
        raise SecretStoreError(f"DPAPI 解密失败（错误码 {ctypes.get_last_error()}）")
    return _blob_bytes(out_blob)


def is_available() -> bool:
    return sys.platform == "win32"


def protect_secret(secret: str) -> str:
    if not isinstance(secret, str) or not secret:
        raise SecretStoreError("密钥不能为空")
    encrypted = _protect_bytes(secret.encode("utf-8"))
    return PREFIX + base64.urlsafe_b64encode(encrypted).decode("ascii")


def unprotect_secret(token: str) -> str:
    if not isinstance(token, str) or not token.startswith(PREFIX):
        raise SecretStoreError("密钥格式无法识别")
    try:
        raw = base64.urlsafe_b64decode(token[len(PREFIX):].encode("ascii"))
    except Exception as exc:  # noqa: BLE001
        raise SecretStoreError("密钥编码损坏") from exc
    data = _unprotect_bytes(raw)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SecretStoreError("密钥内容损坏") from exc
