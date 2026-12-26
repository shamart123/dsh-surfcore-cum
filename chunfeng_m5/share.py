"""Tailscale 手机访问：来源判断、配对码与 HttpOnly Cookie 令牌。

设计目标：
- 默认仍是本机回环访问；只有显式开启分享模式才监听 0.0.0.0；
- 分享模式下，非本机来源必须是 Tailscale 地址（100.64.0.0/10 或
  fd7a:115c:a1e0::/48）；校园网/公网来源直接被拒绝；
- 手机首次打开只显示静态页面和配对门，用电脑上显示的 8 位配对码换
  HttpOnly + SameSite=Strict 的 Cookie；之后 HTTP API 与 WebSocket 都用
  同一个 Cookie 校验。
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .secret_store import (
    is_available as dpapi_available,
    protect_secret,
    unprotect_secret,
)

COOKIE_NAME = "chunfeng_auth"
PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIR_CODE_LEN = 8
_PAIR_MAX_FAILS = 8
_PAIR_WINDOW_S = 600.0
_COOKIE_MAX_AGE = 30 * 24 * 3600
_TOKEN_TTL_S = _COOKIE_MAX_AGE

_TAILSCALE_NETS = (
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)


def normalize_address(value: Any) -> str:
    """把 ``::ffff:100.x.x.x`` 折叠成 IPv4 字符串，去掉 IPv6 scope。"""
    text = str(value or "").strip()
    if text.startswith("[") and "]" in text:
        text = text[1:text.index("]")]
    text = text.split("%", 1)[0]
    if text.lower().startswith("::ffff:"):
        text = text[7:]
    return text


def parse_ip(value: Any) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(normalize_address(value))
    except ValueError:
        return None


def is_loopback_ip(value: Any) -> bool:
    ip = parse_ip(value)
    return bool(ip is not None and ip.is_loopback)


def is_tailscale_ip(value: Any) -> bool:
    ip = parse_ip(value)
    if ip is None:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in net for net in _TAILSCALE_NETS if ip.version == net.version)


def is_share_source(value: Any) -> bool:
    """分享模式允许的来源：本机回环 + Tailscale 私有网段。"""
    return is_loopback_ip(value) or is_tailscale_ip(value)


def normalize_pair_code(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    return "".join(ch for ch in text if ch in PAIR_ALPHABET)


def format_pair_code(code: str) -> str:
    code = normalize_pair_code(code)
    if len(code) == PAIR_CODE_LEN:
        return f"{code[:4]}-{code[4:]}"
    return code


def tailscale_ipv4(timeout: float = 2.0) -> str | None:
    """尽量找到本机 Tailscale IPv4；找不到时返回 None，不抛异常。"""
    candidates = ["tailscale"]
    if os.name == "nt":
        candidates.insert(0, r"C:\Program Files\Tailscale\tailscale.exe")
        candidates.insert(1, r"C:\Program Files (x86)\Tailscale\tailscale.exe")
    seen: set[str] = set()
    for exe in candidates:
        if exe != "tailscale" and not Path(exe).exists():
            continue
        if exe == "tailscale" and shutil.which(exe) is None:
            continue
        resolved = shutil.which(exe) if exe == "tailscale" else exe
        key = os.path.normcase(os.path.abspath(resolved or exe))
        if key in seen:
            continue
        seen.add(key)
        try:
            result = subprocess.run(
                [resolved or exe, "ip", "-4"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        for line in (result.stdout or "").splitlines():
            ip = parse_ip(line.strip())
            if ip is not None and is_tailscale_ip(ip):
                return str(ip)
    return None


class ShareAccess:
    """保存配对码与访问令牌；线程安全，可持久化到本机文件。"""

    def __init__(
        self,
        state_path: str | Path | None = None,
        pair_code: str | None = None,
        token_ttl_seconds: float = _TOKEN_TTL_S,
    ) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._state_path = Path(state_path) if state_path else None
        self._token_ttl_s = max(1.0, float(token_ttl_seconds))
        if pair_code:
            normalized = normalize_pair_code(pair_code)
            if len(normalized) < 6:
                raise ValueError("pair_code too short")
            self._pair_code = normalized
            self._token = secrets.token_urlsafe(32)
            self._token_expires_at = time.time() + self._token_ttl_s
            self._persist()
        else:
            loaded = self._load()
            if loaded is not None:
                self._pair_code, self._token, self._token_expires_at = loaded
                # 把旧版明文状态迁移成 DPAPI 保护格式。
                self._persist()
            else:
                self._pair_code = self._new_code()
                self._token = secrets.token_urlsafe(32)
                self._token_expires_at = time.time() + self._token_ttl_s
                self._persist()

    @staticmethod
    def _new_code() -> str:
        return "".join(secrets.choice(PAIR_ALPHABET) for _ in range(PAIR_CODE_LEN))

    @staticmethod
    def _encode_token(token: str) -> str:
        if dpapi_available():
            return protect_secret(token)
        return "plain:" + token

    @staticmethod
    def _decode_token(stored: str) -> str:
        if stored.startswith("dpapi:"):
            return unprotect_secret(stored)
        if stored.startswith("plain:"):
            return stored[len("plain:"):]
        # 兼容旧版 version=1 的明文 token，加载后会立即重新写回受保护格式。
        return stored

    def _load(self) -> tuple[str, str, float] | None:
        if self._state_path is None or not self._state_path.exists():
            return None
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        code = normalize_pair_code(data.get("pair_code"))
        stored_token = str(data.get("token") or "")
        if len(code) != PAIR_CODE_LEN or not stored_token:
            return None
        try:
            token = self._decode_token(stored_token)
        except Exception:  # noqa: BLE001 - 密文损坏/换 Windows 账户时重新配对
            return None
        if len(token) < 24:
            return None
        try:
            expires_at = float(data.get("expires_at") or 0)
        except (TypeError, ValueError):
            expires_at = 0.0
        if expires_at <= 0:
            expires_at = time.time() + self._token_ttl_s
        return code, token, expires_at
        return None

    def _persist(self) -> None:
        if self._state_path is None:
            return
        tmp = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "pair_code": self._pair_code,
                        "token": self._encode_token(self._token),
                        "expires_at": self._token_expires_at,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.replace(tmp, self._state_path)
            if os.name != "nt":
                try:
                    os.chmod(self._state_path, 0o600)
                except OSError:
                    pass
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass

    @property
    def pair_code(self) -> str:
        return format_pair_code(self._pair_code)

    @property
    def token(self) -> str:
        return self._token

    @property
    def token_expires_at(self) -> float:
        return self._token_expires_at

    def verify_token(self, value: str | None) -> bool:
        if not value:
            return False
        if time.time() >= self._token_expires_at:
            return False
        return hmac.compare_digest(str(value).strip(), self._token)

    def token_from_cookie(self, header: str | None) -> str | None:
        for part in str(header or "").split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name.strip() == COOKIE_NAME:
                return value.strip()
        return None

    def cookie_header(self, max_age: int | None = None) -> str:
        if max_age is None:
            remaining = max(0, int(self._token_expires_at - time.time()))
            max_age = min(_COOKIE_MAX_AGE, remaining)
        return (
            f"{COOKIE_NAME}={self._token}; Path=/; HttpOnly; "
            f"SameSite=Strict; Max-Age={int(max_age)}"
        )

    def attempt_pair(self, client_ip: str, code: Any) -> tuple[bool, str]:
        normalized = normalize_pair_code(code)
        now = time.time()
        key = normalize_address(client_ip) or "unknown"
        with self._lock:
            recent = [stamp for stamp in self._failures.get(key, []) if now - stamp < _PAIR_WINDOW_S]
            self._failures[key] = recent
            if len(recent) >= _PAIR_MAX_FAILS:
                return False, "rate_limited"
            if hmac.compare_digest(normalized, self._pair_code):
                if time.time() >= self._token_expires_at:
                    self._token = secrets.token_urlsafe(32)
                    self._token_expires_at = time.time() + self._token_ttl_s
                    self._persist()
                self._failures.pop(key, None)
                return True, "ok"
            recent.append(now)
            self._failures[key] = recent
            return False, "bad_code"

    def rotate(self) -> str:
        """重置配对码与访问令牌：所有已配对设备立即失效，需要重新配对。"""
        with self._lock:
            self._pair_code = self._new_code()
            self._token = secrets.token_urlsafe(32)
            self._token_expires_at = time.time() + self._token_ttl_s
            self._failures.clear()
            self._persist()
            return self.pair_code


def first_list(items: Iterable[str]) -> str:
    for item in items:
        return item
    return ""
