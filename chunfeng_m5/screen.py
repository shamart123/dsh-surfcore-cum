"""M5.5 屏幕共看：图像校验与内存帧工具。

画面只以 data URL 形式在内存中流转，不写入本机数据库或磁盘。
"""
from __future__ import annotations

import base64
import binascii
import re
import urllib.parse
from typing import Any


MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_MIME = {"image/jpeg": (b"\xff\xd8\xff", "jpg"), "image/png": (b"\x89PNG\r\n\x1a\n", "png"), "image/webp": (b"RIFF", "webp")}


class ScreenError(ValueError):
    pass


def is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url)).hostname or "").lower()
    except ValueError:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def normalize_openai_url(base_url: str) -> str:
    """把服务地址补成 /chat/completions。"""
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise ScreenError("接口地址为空")
    if not base.startswith(("http://", "https://")):
        raise ScreenError("接口地址必须以 http:// 或 https:// 开头")
    parsed = urllib.parse.urlparse(base)
    path = parsed.path.rstrip("/")
    if path.endswith("/chat/completions"):
        return base
    if path.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def parse_image_data_url(image: Any) -> tuple[str, bytes]:
    """校验并解析图片 data URL；仅允许 PNG/JPEG/WebP，大小受限。"""
    if not isinstance(image, str):
        raise ScreenError("画面必须是图片 data URL")
    if len(image) > 6_000_000:
        raise ScreenError("画面过大")
    match = re.match(r"^data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=\s]+)$", image)
    if not match:
        raise ScreenError("只接受 PNG/JPEG/WebP 的 base64 图片")
    mime = match.group(1).lower()
    try:
        raw = base64.b64decode(match.group(2), validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ScreenError("图片 base64 不合法") from exc
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ScreenError("画面大小超出限制")
    magic, _ = IMAGE_MIME[mime]
    if mime == "image/webp":
        ok = raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    else:
        ok = raw.startswith(magic)
    if not ok:
        raise ScreenError("图片内容与声明的格式不符")
    return mime, raw
