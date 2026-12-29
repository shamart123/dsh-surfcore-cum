"""M3 本机 HTTP + WebSocket 服务（纯标准库，无第三方依赖）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import queue
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .app import ChunfengApp
from .surfcore import SurfCoreError
from .share import (
    ShareAccess,
    is_loopback_ip,
    is_share_source,
    is_tailscale_ip,
    tailscale_ipv4,
)

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_WS_PAYLOAD = 4 * 1024 * 1024


def _export_time_text(ms: int) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ms) / 1000))
    except (OverflowError, OSError, ValueError):
        return ""


def _conversation_export_text(data: dict[str, Any]) -> str:
    conv = data.get("conversation") or {}
    rows = data.get("messages") or []
    role_labels = {"user": "用户", "assistant": "助手", "system": "系统提示"}
    lines = [
        "春风·伴侣 · 对话导出",
        f"标题：{conv.get('title') or '新会话'}",
        f"会话 ID：{conv.get('id')}",
        f"消息数：{len(rows)}",
        f"导出时间：{_export_time_text(int(data.get('exported_at') or 0))}",
        "",
    ]
    for row in rows:
        role = str(row.get("role") or "")
        label = role_labels.get(role, role or "未知")
        at = int(row.get("at") or 0)
        stamp = _export_time_text(at) if at else "时间未知"
        lines.append("=" * 48)
        lines.append(f"[{stamp}] {label}")
        lines.append(str(row.get("text") or ""))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class WsClient:
    """一条 WebSocket 连接；发送加锁，读帧只在处理线程中进行。"""

    def __init__(self, sock: Any, rfile: Any) -> None:
        self.sock = sock
        self.rfile = rfile
        self._send_lock = threading.Lock()
        self.closed = False

    def send_frame(self, opcode: int, payload: bytes = b"") -> None:
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))
        length = len(payload)
        if length < 126:
            header.append(length)
        elif length < 65536:
            header.append(126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", length))
        with self._send_lock:
            if self.closed:
                raise ConnectionError("connection closed")
            self.sock.sendall(bytes(header) + payload)

    def send_json(self, obj: Any) -> None:
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_frame(0x1, data)

    def send_pong(self, payload: bytes) -> None:
        self.send_frame(0xA, payload)

    def send_close(self, code: int = 1000) -> None:
        try:
            self.send_frame(0x8, struct.pack("!H", code))
        except Exception:
            pass

    def close(self) -> None:
        self.closed = True
        try:
            self.sock.close()
        except Exception:
            pass

    def read_frame(self) -> tuple[bool, int, bytes] | None:
        head = self.rfile.read(2)
        if not head or len(head) < 2:
            return None
        b1, b2 = head[0], head[1]
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            ext = self.rfile.read(2)
            if len(ext) < 2:
                return None
            length = struct.unpack("!H", ext)[0]
        elif length == 127:
            ext = self.rfile.read(8)
            if len(ext) < 8:
                return None
            length = struct.unpack("!Q", ext)[0]
        if length > MAX_WS_PAYLOAD:
            raise ValueError("WebSocket 帧过大")
        mask = self.rfile.read(4) if masked else None
        if masked and (mask is None or len(mask) < 4):
            return None
        data = self.rfile.read(length) if length else b""
        if len(data) < length:
            return None
        if masked and mask is not None:
            data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
        return fin, opcode, data


class QueuedWsClient:
    """给业务线程用的 WS 客户端：发消息只入有界队列，真实网络 IO 在独立写线程。

    这样慢浏览器或半开连接不会在 app.lock 内阻塞热键、停止入队和状态机。
    """

    def __init__(self, ws: WsClient, maxsize: int = 256) -> None:
        self.ws = ws
        self._queue: "queue.Queue[dict[str, Any] | None]" = queue.Queue(maxsize=maxsize)
        self.closed = False
        self._thread = threading.Thread(target=self._writer, name="chunfeng-ws-writer", daemon=True)
        self._thread.start()

    def send_json(self, obj: Any) -> None:
        if self.closed:
            raise ConnectionError("connection closed")
        try:
            self._queue.put_nowait(obj)
        except queue.Full as exc:
            self.close()
            raise ConnectionError("outbound queue full") from exc

    def _writer(self) -> None:
        while True:
            item = self._queue.get()
            if item is None or self.closed:
                return
            try:
                self.ws.send_json(item)
            except Exception:
                self.closed = True
                try:
                    self.ws.close()
                except Exception:
                    pass
                return

    def close(self) -> None:
        self.closed = True
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self.ws.close()


class ChunfengHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    app: ChunfengApp
    static_dir: Path


class ChunfengHandler(BaseHTTPRequestHandler):
    server: ChunfengHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - 标准库签名
        return

    # -------------------------------------------------------------- 响应工具
    def _send_json(self, status: int, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path) -> None:
        try:
            data = path.read_bytes()
        except OSError:
            self._send_json(404, {"error": "not found"})
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if path.suffix in (".html", ".js", ".css", ".svg", ".json"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self, max_bytes: int = 1_000_000) -> Any:
        length = int(self.headers.get("Content-Length") or "0")
        if length < 0 or length > max_bytes:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _discard_body(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if 0 < length <= 6_500_000:
            self.rfile.read(length)

    def _client_ip(self) -> str:
        return str(self.client_address[0])

    def _host_allowed(self, host: str) -> bool:
        port = int(self.server.server_address[1])
        if not getattr(self.server, "share", False):
            return host in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
        try:
            parsed = urlsplit("//" + host)
        except ValueError:
            return False
        if parsed.port != port:
            return False
        hostname = (parsed.hostname or "").lower()
        if hostname in ("127.0.0.1", "localhost", "::1"):
            return True
        if is_tailscale_ip(hostname):
            return True
        return hostname.endswith(".ts.net")

    def _trusted_request(self) -> bool:
        """只接受本机或（分享模式下）Tailscale 来源，并校验 Host/Origin。"""
        port = int(self.server.server_address[1])
        share = bool(getattr(self.server, "share", False))
        host = (self.headers.get("Host") or "").strip().lower()
        if share and not is_share_source(self._client_ip()):
            self._discard_body()
            self._send_json(403, {"error": "forbidden source"})
            return False
        if not self._host_allowed(host):
            self._discard_body()
            self._send_json(403, {"error": "forbidden host"})
            return False
        if (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
            self._discard_body()
            self._send_json(403, {"error": "cross-site request forbidden"})
            return False
        origin = self.headers.get("Origin")
        if origin is not None:
            if share:
                try:
                    parsed_origin = urlsplit(origin.strip().lower())
                except ValueError:
                    parsed_origin = None
                if (
                    parsed_origin is None
                    or parsed_origin.scheme not in ("http", "https")
                    or parsed_origin.netloc != host
                ):
                    self._discard_body()
                    self._send_json(403, {"error": "forbidden origin"})
                    return False
            else:
                hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
                if origin.strip().lower() not in {f"http://{h}" for h in hosts}:
                    self._discard_body()
                    self._send_json(403, {"error": "forbidden origin"})
                    return False
        return True

    def _auth_required(self) -> bool:
        return bool(getattr(self.server, "share", False)) and not is_loopback_ip(self._client_ip())

    def _authenticated(self) -> bool:
        if not self._auth_required():
            return True
        access = getattr(self.server, "access", None)
        if access is None:
            return False
        token = access.token_from_cookie(self.headers.get("Cookie"))
        return access.verify_token(token)

    def _auth_status(self) -> dict[str, Any]:
        required = self._auth_required()
        return {
            "share": bool(getattr(self.server, "share", False)),
            "required": required,
            "authenticated": True if not required else self._authenticated(),
            "local": is_loopback_ip(self._client_ip()),
        }

    def _require_auth(self) -> bool:
        if self._authenticated():
            return True
        self._discard_body()
        self._send_json(401, {"error": "需要先在电脑端配对", "auth_required": True})
        return False

    def _handle_pair(self, data: Any) -> None:
        if not isinstance(data, dict):
            self._send_json(400, {"error": "请求体必须是对象"})
            return
        access = getattr(self.server, "access", None)
        if access is None:
            self._send_json(404, {"error": "手机访问未开启"})
            return
        ok, reason = access.attempt_pair(self._client_ip(), data.get("code"))
        if not ok:
            status = 429 if reason == "rate_limited" else 401
            message = "尝试次数过多，请十分钟后再试" if reason == "rate_limited" else "配对码不正确"
            self._send_json(status, {"error": message})
            return
        self._send_json(
            200,
            {"ok": True, **self._auth_status()},
            extra_headers={"Set-Cookie": access.cookie_header()},
        )

    # -------------------------------------------------------------- GET
    def do_GET(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        app = self.server.app
        if not self._trusted_request():
            return
        if path == "/api/auth/status":
            self._send_json(200, self._auth_status())
            return
        if path == "/api/share/info":
            if not is_loopback_ip(self._client_ip()):
                self._send_json(403, {"error": "只能在本机查看配对码"})
                return
            if not getattr(self.server, "share", False):
                self._send_json(200, {"enabled": False})
                return
            access = getattr(self.server, "access", None)
            self._send_json(200, {
                "enabled": True,
                "url": getattr(self.server, "public_url", ""),
                "pair_code": access.pair_code if access is not None else "",
                "tailscale_ip": tailscale_ipv4(),
            })
            return
        if path == "/ws":
            if not self._require_auth():
                return
            self._handle_ws()
            return
        if path in ("/", "/index.html"):
            self._send_file(self.server.static_dir / "index.html")
            return
        if path.startswith("/static/"):
            relative = path[len("/static/"):]
            target = (self.server.static_dir / relative).resolve()
            root = self.server.static_dir.resolve()
            if root != target and root not in target.parents:
                self._send_json(403, {"error": "forbidden"})
                return
            self._send_file(target)
            return
        if path.startswith("/api/") and not self._require_auth():
            return
        if path == "/api/state":
            with app.lock:
                payload = {
                    "snapshot": app._state_payload_locked(),
                    "device": app.device_state(),
                    "messages": app.history(30),
                    "actual": app.machine.actual_fields(),
                    "screen": app._screen_status_locked(),
                    "rhythm": app._rhythm_payload_locked(),
                    "conversations": app.conversations_payload(),
                }
            self._send_json(200, payload)
            return
        if path == "/api/device/diagnostics":
            self._send_json(200, app.device_diagnostics_payload())
            return
        if path == "/api/screen/state":
            self._send_json(200, app.screen_payload())
            return
        if path == "/api/rhythm/state":
            self._send_json(200, app.rhythm_payload())
            return
        if path == "/api/history":
            query = parse_qs(parts.query)
            try:
                limit = int((query.get("limit") or ["50"])[0])
            except ValueError:
                limit = 50
            conversation_id: int | None = None
            raw_conversation = (query.get("conversation_id") or [""])[0]
            if raw_conversation:
                try:
                    conversation_id = int(raw_conversation)
                except ValueError:
                    self._send_json(400, {"error": "conversation_id 必须是整数"})
                    return
            messages = app.history(limit, conversation_id)
            self._send_json(
                200,
                {
                    "messages": messages,
                    "conversation_id": int(conversation_id if conversation_id is not None else app._active_conversation_id),
                },
            )
            return
        if path == "/api/conversations":
            self._send_json(200, app.conversations_payload())
            return
        if path == "/api/conversation/export":
            query = parse_qs(parts.query)
            fmt = str((query.get("format") or ["txt"])[0]).strip().lower()
            if fmt not in ("txt", "json"):
                self._send_json(400, {"error": "format 只能是 txt 或 json"})
                return
            raw_conversation = (query.get("conversation_id") or [""])[0]
            conversation_id: int | None = None
            if raw_conversation:
                try:
                    conversation_id = int(raw_conversation)
                except ValueError:
                    self._send_json(400, {"error": "conversation_id 必须是整数"})
                    return
            try:
                export_data = app.export_conversation(conversation_id)
            except KeyError:
                self._send_json(404, {"error": "会话不存在"})
                return
            if fmt == "json":
                body = json.dumps(export_data, ensure_ascii=False, indent=2).encode("utf-8")
                ctype = "application/json; charset=utf-8"
            else:
                body = _conversation_export_text(export_data).encode("utf-8")
                ctype = "text/plain; charset=utf-8"
            filename = f"chunfeng-conversation-{export_data['conversation']['id']}.{fmt}"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/debug":
            self._send_json(200, app.debug_info())
            return
        if path == "/api/settings":
            self._send_json(200, app.settings_payload())
            return
        if path == "/api/portraits":
            self._send_json(200, {"portraits": app.portraits_payload()})
            return
        if path.startswith("/api/portraits/file/"):
            filename = path[len("/api/portraits/file/"):]
            target = app.portrait_path(filename)
            if target is None:
                self._send_json(404, {"error": "portrait not found"})
                return
            self._send_file(target)
            return
        if path == "/api/memories":
            self._send_json(200, {"memories": app.memories()})
            return
        if path == "/api/device_events":
            query = parse_qs(parts.query)
            try:
                limit = int((query.get("limit") or ["100"])[0])
            except ValueError:
                limit = 100
            self._send_json(200, {"events": app.device_events(limit)})
            return
        if path == "/api/device":
            with app.lock:
                payload = {
                    "device": app.device_state(),
                    "backend": app.device_backend,
                    "devices": list(app.device_devices),
                    "known_devices": app.known_devices_payload(),
                    "status": app.device_status(),
                }
            self._send_json(200, payload)
            return
        self._send_json(404, {"error": "not found"})

    # -------------------------------------------------------------- POST
    def do_POST(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        app = self.server.app
        if not self._trusted_request():
            return
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            self._discard_body()
            self._send_json(415, {"error": "Content-Type 必须是 application/json"})
            return
        if path == "/api/admin/shutdown":
            # Loopback-only control endpoint used by the SurfCore extension.
            # The bearer token is injected into the child environment only by the
            # supervisor that started this Spring process.
            expected = os.environ.get("CHUNFENG_ADMIN_TOKEN", "")
            supplied = self.headers.get("X-Chunfeng-Admin-Token") or ""
            if not is_loopback_ip(self._client_ip()):
                self._discard_body()
                self._send_json(403, {"error": "只能在本机关闭服务"})
                return
            if not expected or not hmac.compare_digest(expected, supplied):
                self._discard_body()
                self._send_json(403, {"error": "管理令牌无效"})
                return
            try:
                self._read_json(4096)
            except Exception as exc:  # noqa: BLE001
                self._send_json(400, {"error": f"JSON 请求体不合法: {exc}"})
                return
            try:
                # shutdown() sends stop.system when active and closes the device
                # transport before the response below is sent.
                app.shutdown()
                self._send_json(200, {"ok": True, "stopped": True})
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": f"优雅关闭失败: {exc}"})
            return
        if path not in ("/api/auth/pair", "/api/share/reset") and not self._require_auth():
            return
        try:
            if path == "/api/portraits/upload":
                max_bytes = 12_000_000
            elif path == "/api/screen/frame":
                max_bytes = 6_500_000
            else:
                max_bytes = 1_000_000
            data = self._read_json(max_bytes)
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"error": f"JSON 请求体不合法: {exc}"})
            return
        if path == "/api/auth/pair":
            self._handle_pair(data)
            return
        if path == "/api/share/reset":
            if not is_loopback_ip(self._client_ip()):
                self._send_json(403, {"error": "只能在本机重置配对"})
                return
            access = getattr(self.server, "access", None)
            if access is None:
                self._send_json(404, {"error": "手机访问未开启"})
                return
            pair_code = access.rotate()
            self._send_json(200, {
                "ok": True,
                "pair_code": pair_code,
                "url": getattr(self.server, "public_url", ""),
                "expires_in": max(0, int(access.token_expires_at - time.time())),
            })
            return
        if path == "/api/screen/start":
            ok, err = app.screen_start()
            if not ok:
                self._send_json(400, {"error": err})
                return
            self._send_json(200, {"ok": True, **app.screen_payload()})
            return
        if path == "/api/screen/pause":
            app.screen_pause("已暂停")
            self._send_json(200, {"ok": True, **app.screen_payload()})
            return
        if path == "/api/screen/stop":
            app.screen_stop("已结束")
            self._send_json(200, {"ok": True, **app.screen_payload()})
            return
        if path == "/api/rhythm":
            if not isinstance(data, dict):
                self._send_json(400, {"error": "请求体必须是对象"})
                return
            ok, result = app.submit_rhythm(data.get("motion"), data.get("playing", True))
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"ok": True, **result})
            return
        if path == "/api/screen/frame":
            if not isinstance(data, dict):
                self._send_json(400, {"error": "请求体必须是对象"})
                return
            ok, err = app.submit_screen_frame(data.get("image"), bool(data.get("changed")))
            if not ok:
                self._send_json(400, {"error": err})
                return
            self._send_json(200, {"ok": True, "queued": True})
            return
        if path == "/api/settings":
            ok, err = app.update_settings(data)
            if not ok:
                self._send_json(400, {"error": err})
                return
            self._send_json(200, app.settings_payload())
            return
        if path == "/api/portraits/upload":
            if not isinstance(data, dict):
                self._send_json(400, {"error": "请求体必须是对象"})
                return
            ok, result = app.import_portrait(data.get("filename"), data.get("data"))
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"ok": True, **result})
            return
        if path == "/api/portraits/delete":
            if not isinstance(data, dict):
                self._send_json(400, {"error": "请求体必须是对象"})
                return
            ok, result = app.delete_portrait(data.get("portrait"))
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"ok": True, **result})
            return
        if path == "/api/history/clear":
            conversation_id: int | None = None
            if isinstance(data, dict) and data.get("conversation_id") is not None:
                if not isinstance(data.get("conversation_id"), int):
                    self._send_json(400, {"error": "conversation_id 必须是整数"})
                    return
                conversation_id = int(data["conversation_id"])
            try:
                count = app.clear_history(conversation_id)
            except KeyError:
                self._send_json(404, {"error": "会话不存在"})
                return
            self._send_json(200, {"ok": True, "count": count})
            return
        if path == "/api/call/mode":
            if not isinstance(data, dict) or not isinstance(data.get("enabled"), bool):
                self._send_json(400, {"error": "enabled 必须是布尔值"})
                return
            self._send_json(200, app.set_call_mode(bool(data["enabled"])))
            return
        if path == "/api/call/interrupt":
            self._send_json(200, app.interrupt_call_reply())
            return
        if path == "/api/memory/import-conversation":
            conversation_id: int | None = None
            if isinstance(data, dict) and data.get("conversation_id") is not None:
                if not isinstance(data.get("conversation_id"), int):
                    self._send_json(400, {"error": "conversation_id 必须是整数"})
                    return
                conversation_id = int(data["conversation_id"])
            try:
                result = app.import_conversation_memory(conversation_id)
            except KeyError:
                self._send_json(404, {"error": "会话不存在"})
                return
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except SurfCoreError as exc:
                self._send_json(502, {"error": str(exc)})
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": f"导入记忆失败：{str(exc)[:200]}"})
                return
            self._send_json(200, result)
            return
        if path == "/api/conversations":
            if not isinstance(data, dict):
                self._send_json(400, {"error": "请求体必须是对象"})
                return
            action = str(data.get("action") or "")
            if action == "create":
                conversation = app.create_conversation(str(data.get("title") or "新会话"))
                self._send_json(200, {"ok": True, "conversation": conversation, **app.conversations_payload()})
                return
            raw_id = data.get("conversation_id")
            if not isinstance(raw_id, int):
                self._send_json(400, {"error": "conversation_id 必须是整数"})
                return
            if action == "select":
                conversation = app.select_conversation(raw_id)
                if conversation is None:
                    self._send_json(404, {"error": "会话不存在"})
                    return
                self._send_json(200, {"ok": True, "conversation": conversation, **app.conversations_payload()})
                return
            if action == "rename":
                title = str(data.get("title") or "").strip()
                if not title:
                    self._send_json(400, {"error": "会话标题不能为空"})
                    return
                conversation = app.rename_conversation(raw_id, title)
                if conversation is None:
                    self._send_json(404, {"error": "会话不存在"})
                    return
                self._send_json(200, {"ok": True, "conversation": conversation, **app.conversations_payload()})
                return
            if action == "delete":
                deleted = app.delete_conversation(raw_id)
                if deleted is None:
                    self._send_json(404, {"error": "会话不存在"})
                    return
                self._send_json(200, {"ok": True, **deleted})
                return
            self._send_json(400, {"error": "action 只能是 create、select、rename 或 delete"})
            return
        if path == "/api/device/scan":
            ok, result = app.device_scan()
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"devices": result})
            return
        if path == "/api/device/connect":
            device_id = data.get("device_id") if isinstance(data, dict) else None
            ok, result = app.device_connect(device_id)
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"ok": True, "device": result})
            return
        if path == "/api/device/disconnect":
            ok, result = app.device_disconnect()
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"ok": True, "device": result})
            return
        if path == "/api/mock":
            action = data.get("action") if isinstance(data, dict) else None
            if action not in ("connect", "disconnect"):
                self._send_json(400, {"error": "action 只能是 connect 或 disconnect"})
                return
            ok = app.post_mock(action)
            if not ok:
                self._send_json(400, {"error": "Mock 未启用或动作不可用"})
                return
            with app.lock:
                self._send_json(200, {"snapshot": app._state_payload_locked(), "device": app.device_state()})
            return
        if path == "/api/memories":
            if not isinstance(data, dict):
                self._send_json(400, {"error": "请求体必须是对象"})
                return
            ok, result = app.add_memory(data.get("text"), data.get("kind", "其他"))
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"ok": True, "memory": result, "memories": app.memories()})
            return
        if path == "/api/memories/delete":
            memory_id = data.get("memory_id") if isinstance(data, dict) else None
            ok, err = app.delete_memory(memory_id)
            if not ok:
                self._send_json(400, {"error": err})
                return
            self._send_json(200, {"ok": True, "memories": app.memories()})
            return
        if path == "/api/memories/update":
            if not isinstance(data, dict):
                self._send_json(400, {"error": "请求体必须是对象"})
                return
            ok, result = app.update_memory(data.get("memory_id"), data.get("text"), data.get("kind", "其他"))
            if not ok:
                self._send_json(400, {"error": result})
                return
            self._send_json(200, {"ok": True, "memory": result, "memories": app.memories()})
            return
        if path == "/api/debug/action":
            action = data.get("action") if isinstance(data, dict) else None
            if action not in ("connect", "disconnect"):
                self._send_json(400, {"error": "未知调试动作"})
                return
            ok = app.post_mock(action)
            if not ok:
                self._send_json(400, {"error": "动作不可用"})
                return
            with app.lock:
                self._send_json(200, {"ok": True, "actual": app.machine.actual_fields(), "device": app.device_state()})
            return
        if path == "/api/debug/simulate":
            event = data.get("event") if isinstance(data, dict) else None
            if event not in ("connect", "stop"):
                self._send_json(400, {"error": "event 只能是 connect 或 stop"})
                return
            ok, message = app.simulate_event(event)
            if not ok:
                self._send_json(400, {"error": message})
                return
            self._send_json(200, {"ok": True, "message": message})
            return
        self._send_json(404, {"error": "not found"})

    # -------------------------------------------------------------- WebSocket
    def _handle_ws(self) -> None:
        key = self.headers.get("Sec-WebSocket-Key")
        if not key:
            self._send_json(400, {"error": "缺少 Sec-WebSocket-Key"})
            return
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        response = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        self.connection.sendall(response.encode("ascii"))
        self.close_connection = True
        app = self.server.app
        ws = WsClient(self.connection, self.rfile)
        client = QueuedWsClient(ws)
        app.add_client(client)
        buffer = bytearray()
        fragment_opcode: int | None = None
        try:
            while not client.closed:
                frame = ws.read_frame()
                if frame is None:
                    break
                fin, opcode, data = frame
                if opcode == 0x8:
                    ws.send_close()
                    break
                if opcode == 0x9:
                    ws.send_pong(data)
                    continue
                if opcode == 0xA:
                    continue
                if opcode == 0x0:
                    if fragment_opcode is None:
                        continue
                    if len(buffer) + len(data) > MAX_WS_PAYLOAD:
                        try:
                            ws.send_close()
                        except Exception:
                            pass
                        break
                    buffer.extend(data)
                    if fin:
                        if fragment_opcode == 0x1:
                            self._on_ws_text(app, client, bytes(buffer))
                        buffer.clear()
                        fragment_opcode = None
                    continue
                if opcode == 0x1:
                    if fin:
                        self._on_ws_text(app, client, data)
                    else:
                        if len(data) > MAX_WS_PAYLOAD:
                            try:
                                ws.send_close()
                            except Exception:
                                pass
                            break
                        fragment_opcode = 0x1
                        buffer = bytearray(data)
                    continue
                # 二进制帧忽略
        except Exception:
            pass
        finally:
            app.remove_client(client)
            client.close()

    def _on_ws_text(self, app: ChunfengApp, client: QueuedWsClient, data: bytes) -> None:
        try:
            message = json.loads(data.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            try:
                client.send_json(
                    app._error_envelope("internal_error", f"不是合法 JSON: {exc}", reply_to=None)
                )
            except Exception:
                pass
            return
        try:
            app.handle_envelope(message, client)
        except Exception as exc:  # noqa: BLE001 - 单条坏消息不能把最后一个客户端误判掉线
            try:
                client.send_json(app._error_envelope("internal_error", f"处理消息失败: {exc}"))
            except Exception:
                pass


class LocalServer:
    """本机服务包装：后台线程跑 HTTP/WS，默认只监听 127.0.0.1。"""

    def __init__(
        self,
        app: ChunfengApp,
        host: str = "127.0.0.1",
        port: int = 8765,
        static_dir: str | Path | None = None,
        share: bool = False,
        share_state_path: str | Path | None = None,
        pair_code: str | None = None,
        public_url: str | None = None,
    ) -> None:
        self.app = app
        directory = Path(static_dir) if static_dir is not None else Path(__file__).parent / "web"
        self.httpd = ChunfengHTTPServer((host, int(port)), ChunfengHandler)
        self.host = self.httpd.server_address[0]
        self.port = int(self.httpd.server_address[1])
        self.httpd.app = app
        self.httpd.static_dir = directory.resolve()
        self.httpd.share = bool(share)
        self.httpd.access = ShareAccess(share_state_path, pair_code=pair_code) if share else None
        tailscale_ip = tailscale_ipv4() if share and not public_url else None
        self.httpd.public_url = (
            public_url
            or (f"http://{tailscale_ip or '127.0.0.1'}:{self.port}/" if share else "")
        )
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="chunfeng-http", daemon=True)

    @property
    def url(self) -> str:
        display_host = "127.0.0.1" if self.host in ("0.0.0.0", "::") else self.host
        return f"http://{display_host}:{self.port}/"

    @property
    def share_url(self) -> str:
        return str(getattr(self.httpd, "public_url", "") or "")

    def start(self) -> "LocalServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=2)
