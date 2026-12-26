"""设备适配器：Mock、Intiface（Buttplug WebSocket）与 DK-PTPRO 原生 BLE。

这一层只负责"把设备能力映射成统一接口"和"把命令落到硬件"，不做会话策略与安全上限；
上限、冷却、看门狗由 SafetyGovernor / DeviceDaemon 负责。
"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import os
import re
import socket
import struct
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import urlsplit


class AdapterError(RuntimeError):
    """适配器层错误。code 使用设备协议的错误码。"""

    def __init__(self, message: str, code: str = "invalid_command") -> None:
        super().__init__(message)
        self.code = code


class DeviceAdapter(ABC):
    backend: str = "base"

    def is_alive(self) -> bool:
        """适配器连接是否仍然有效；守护每轮 tick 都以它作为设备在线事实。"""
        return True

    def loss_reason(self) -> str | None:
        return None

    @abstractmethod
    def scan(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def connect(self, device_id: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def disconnect(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def apply(self, kind: str, level: int, duration_ms: int) -> None:
        raise NotImplementedError

    @abstractmethod
    def zero(self, kind: str) -> None:
        """把单个通道真实归零（命令到期时由守护调用）。"""
        raise NotImplementedError

    @abstractmethod
    def get_outputs(self) -> dict[str, int]:
        """返回硬件侧当前各通道输出；这是设备状态的唯一事实来源。"""
        raise NotImplementedError

    @abstractmethod
    def stop_all(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.stop_all()


class MockAdapter(DeviceAdapter):
    """确定性假设备：一台 mock-1，支持振动/吮吸，记录所有调用便于断言。"""

    backend = "mock"
    DEVICE: dict[str, Any] = {
        "id": "mock-1",
        "name": "Mock Device",
        "backend": "mock",
        "kinds": ["vibration", "suction"],
        "battery": 100,
    }

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.connected: dict[str, Any] | None = None
        self.outputs: dict[str, int] = {}

    def is_alive(self) -> bool:
        return self.connected is not None

    def scan(self) -> list[dict[str, Any]]:
        self.calls.append(("scan",))
        return [dict(self.DEVICE, kinds=list(self.DEVICE["kinds"]))]

    def connect(self, device_id: str) -> dict[str, Any]:
        if device_id != self.DEVICE["id"]:
            raise AdapterError(f"unknown mock device: {device_id}", "invalid_command")
        self.connected = dict(self.DEVICE, kinds=list(self.DEVICE["kinds"]))
        self.outputs = {kind: 0 for kind in self.connected["kinds"]}
        self.calls.append(("connect", device_id))
        return dict(self.connected, kinds=list(self.connected["kinds"]))

    def disconnect(self) -> None:
        self.calls.append(("disconnect",))
        self.connected = None
        self.outputs = {}

    def apply(self, kind: str, level: int, duration_ms: int) -> None:
        if self.connected is None:
            raise AdapterError("not connected", "device_not_connected")
        if kind not in self.connected["kinds"]:
            raise AdapterError(f"unsupported kind: {kind}", "unsupported_capability")
        self.outputs[kind] = level
        self.calls.append(("apply", kind, level, duration_ms))

    def zero(self, kind: str) -> None:
        if self.connected is None:
            raise AdapterError("not connected", "device_not_connected")
        if kind not in self.outputs:
            raise AdapterError(f"unsupported kind: {kind}", "unsupported_capability")
        self.outputs[kind] = 0
        self.calls.append(("zero", kind))

    def get_outputs(self) -> dict[str, int]:
        return dict(self.outputs)

    def stop_all(self) -> None:
        if self.connected is not None:
            for kind in list(self.outputs):
                self.outputs[kind] = 0
        self.calls.append(("stop_all",))

    def close(self) -> None:
        self.stop_all()
        self.calls.append(("close",))


# ---------------------------------------------------------------------------
# Intiface / Buttplug
# ---------------------------------------------------------------------------

class IntifaceTransport(Protocol):
    def connect(self) -> None: ...
    def send_json(self, obj: dict[str, Any]) -> None: ...
    def recv_json(self, timeout: float | None = None) -> dict[str, Any]: ...
    def close(self) -> None: ...


class _StdlibWsTransport:
    """零依赖的最小 WebSocket 客户端，用于连接本机 Intiface Central。"""

    def __init__(self, url: str) -> None:
        self.url = url
        self._sock: socket.socket | None = None
        self._buf = b""

    def connect(self) -> None:
        parts = urlsplit(self.url)
        if parts.scheme != "ws" or not parts.hostname:
            raise OSError(f"不支持的 Intiface 地址: {self.url}")
        port = parts.port or 80
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        sock = socket.create_connection((parts.hostname, port), timeout=4.0)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parts.hostname}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise OSError("WebSocket 握手被关闭")
            data += chunk
        head, rest = data.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            sock.close()
            raise OSError("WebSocket 握手失败: " + head.split(b"\r\n", 1)[0].decode("latin1", "replace"))
        self._sock = sock
        self._buf = rest

    def _read_exact(self, n: int, deadline: float) -> bytes:
        assert self._sock is not None
        while len(self._buf) < n:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out")
            self._sock.settimeout(max(0.01, remaining))
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout as exc:
                raise TimeoutError("timed out") from exc
            if not chunk:
                raise ConnectionError("WebSocket 连接已关闭")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _read_frame(self, deadline: float) -> tuple[bool, int, bytes]:
        assert self._sock is not None
        b1, b2 = self._read_exact(2, deadline)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read_exact(2, deadline))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read_exact(8, deadline))[0]
        mask = self._read_exact(4, deadline) if masked else b""
        payload = self._read_exact(length, deadline)
        if masked:
            payload = bytes(payload[i] ^ mask[i % 4] for i in range(len(payload)))
        return fin, opcode, payload

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._sock is None:
            raise ConnectionError("not connected")
        mask = os.urandom(4)
        n = len(payload)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", n)
        masked = bytes(payload[i] ^ mask[i % 4] for i in range(n))
        self._sock.sendall(bytes(header) + mask + masked)

    def send_json(self, obj: dict[str, Any]) -> None:
        if self._sock is None:
            raise ConnectionError("not connected")
        self._send_frame(1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def recv_json(self, timeout: float | None = None) -> dict[str, Any]:
        if self._sock is None:
            raise ConnectionError("not connected")
        deadline = time.monotonic() + (timeout if timeout is not None else 3.0)
        fragments: list[bytes] = []
        total = 0
        started = False
        max_bytes = 1_000_000
        while True:
            fin, opcode, payload = self._read_frame(deadline)
            if opcode == 9:  # ping
                self._send_frame(10, payload)
                continue
            if opcode == 10:  # pong
                continue
            if opcode == 8:  # close
                raise ConnectionError("Intiface 关闭了连接")
            if opcode in (1, 2):
                if started:
                    raise ValueError("Intiface 帧序列异常")
                fragments = [payload]
                total = len(payload)
                started = True
            elif opcode == 0 and started:
                fragments.append(payload)
                total += len(payload)
            else:
                continue
            if total > max_bytes:
                raise ValueError("Intiface 消息过大")
            if not fin:
                continue
            break
        data = b"".join(fragments).decode("utf-8")
        obj = json.loads(data)
        if not isinstance(obj, dict):
            raise ValueError("Intiface 返回了非对象消息")
        return obj

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


class IntifaceAdapter(DeviceAdapter):
    """通过 Intiface Central（Buttplug JSON over WebSocket）发现/控制设备。"""

    backend = "intiface"
    _ACTUATOR_TO_KIND = {
        "vibrate": "vibration",
        "suction": "suction",
        "rotate": "rotation",
    }

    def __init__(
        self,
        transport: IntifaceTransport | None = None,
        url: str = "ws://127.0.0.1:12345",
        scan_seconds: float = 1.2,
        request_timeout: float = 3.0,
    ) -> None:
        self.url = url
        self.scan_seconds = scan_seconds
        self.request_timeout = request_timeout
        self._transport = transport
        self._transport_connected = False
        self._next_id = 1
        self._devices: dict[int, dict[str, Any]] = {}
        self._active_index: int | None = None
        self._outputs: dict[str, int] = {}
        self._fault: str | None = None

    def is_alive(self) -> bool:
        return (
            self._fault is None
            and self._transport_connected
            and self._active_index is not None
            and self._active_index in self._devices
        )

    def loss_reason(self) -> str | None:
        return self._fault

    # -- 内部 -------------------------------------------------------------
    def _open(self) -> None:
        if self._transport_connected:
            return
        if self._transport is None:
            self._transport = _StdlibWsTransport(self.url)
        try:
            self._transport.connect()
        except Exception as exc:
            raise AdapterError(
                f"无法连接 Intiface Central（{self.url}）。请先手动启动 Intiface Central 并确认它监听本机 12345 端口；本软件不会自动安装或拉起它。",
                "device_not_connected",
            ) from exc
        self._transport_connected = True
        self._fault = None
        try:
            self._request("RequestServerInfo", {"ClientName": "chunfeng", "MessageVersion": 3})
        except AdapterError:
            self._close_transport()
            raise

    def _close_transport(self) -> None:
        if self._transport is not None:
            try:
                self._transport.close()
            except Exception:
                pass
        self._transport_connected = False

    def _send(self, msg_type: str, message: dict[str, Any], device_index: int | None = None) -> int:
        if self._transport is None or not self._transport_connected:
            raise AdapterError("Intiface 连接未建立", "device_not_connected")
        mid = self._next_id
        self._next_id += 1
        obj: dict[str, Any] = {"Id": mid, "MessageType": msg_type, "Message": message}
        if device_index is not None:
            obj["DeviceIndex"] = device_index
        try:
            self._transport.send_json(obj)
        except Exception as exc:
            if self._active_index is not None:
                self._fault = "Intiface 连接已断开"
            self._close_transport()
            raise AdapterError("Intiface 连接已断开，请重新连接", "device_not_connected") from exc
        return mid

    def _remember_device(self, index: Any, device: dict[str, Any], message: dict[str, Any] | None = None) -> None:
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return
        if not isinstance(device, dict):
            device = {}
        messages = device.get("DeviceMessages")
        if not isinstance(messages, dict):
            messages = device.get("Messages") if isinstance(device.get("Messages"), dict) else {}
        name = str(device.get("DeviceDisplayName") or device.get("DeviceName") or f"Intiface 设备 {idx}")
        kinds = self._kinds_from_messages(messages)
        self._devices[idx] = {
            "public": {
                "id": f"intiface:{idx}",
                "name": name,
                "backend": "intiface",
                "kinds": kinds,
                "battery": None,
            },
            "messages": messages,
        }
        if self._active_index == idx:
            self._outputs = {kind: self._outputs.get(kind, 0) for kind in kinds}

    def _handle_event(self, reply: dict[str, Any]) -> bool:
        rtype = reply.get("MessageType")
        if rtype == "DeviceAdded":
            msg = reply.get("Message") if isinstance(reply.get("Message"), dict) else {}
            device = reply.get("Device") if isinstance(reply.get("Device"), dict) else None
            index = reply.get("DeviceIndex")
            if device is None:
                device = msg.get("Device") if isinstance(msg.get("Device"), dict) else msg
                if index is None:
                    index = msg.get("DeviceIndex")
            self._remember_device(index, device, msg)
            return True
        if rtype == "DeviceRemoved":
            idx = reply.get("DeviceIndex")
            is_active = False
            try:
                idx_int = int(idx)
                is_active = idx_int == self._active_index
                self._devices.pop(idx_int, None)
            except (TypeError, ValueError):
                pass
            if is_active:
                self._fault = "Intiface 设备已断开连接"
                self._active_index = None
                self._outputs = {}
            return True
        if rtype == "DeviceList":
            msg = reply.get("Message") if isinstance(reply.get("Message"), dict) else {}
            devices = msg.get("Devices") if isinstance(msg.get("Devices"), list) else reply.get("Devices")
            if isinstance(devices, list):
                for entry in devices:
                    if not isinstance(entry, dict):
                        continue
                    self._handle_event(dict(entry, MessageType="DeviceAdded"))
            return False
        return False

    def _request(self, msg_type: str, message: dict[str, Any], device_index: int | None = None,
                 timeout: float | None = None) -> dict[str, Any]:
        mid = self._send(msg_type, message, device_index)
        deadline = time.monotonic() + (timeout if timeout is not None else self.request_timeout)
        assert self._transport is not None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AdapterError("等待 Intiface 回复超时，请检查 Intiface Central 是否正常运行", "device_not_connected")
            try:
                reply = self._transport.recv_json(remaining)
            except TimeoutError as exc:
                raise AdapterError("等待 Intiface 回复超时，请检查 Intiface Central 是否正常运行", "device_not_connected") from exc
            except Exception as exc:
                if self._active_index is not None:
                    self._fault = "Intiface 连接已断开"
                self._close_transport()
                raise AdapterError("读取 Intiface 消息失败，请检查 Intiface Central 是否仍在运行", "device_not_connected") from exc
            if not isinstance(reply, dict):
                continue
            if self._handle_event(reply):
                continue
            if reply.get("MessageType") == "Error" and reply.get("Id") in (None, mid):
                msg = reply.get("Message") if isinstance(reply.get("Message"), dict) else {}
                code = msg.get("ErrorCode")
                text = msg.get("ErrorMessage") or "Intiface 返回错误"
                raise AdapterError(f"Intiface 错误（{code}）：{text}", "invalid_command")
            if reply.get("Id") == mid:
                return reply

    @classmethod
    def _kinds_from_messages(cls, messages: dict[str, Any]) -> list[str]:
        found: set[str] = set()
        scalar = messages.get("ScalarCmd")
        if isinstance(scalar, list):
            for feat in scalar:
                if isinstance(feat, dict):
                    kind = cls._ACTUATOR_TO_KIND.get(str(feat.get("ActuatorType", "")).lower())
                    if kind:
                        found.add(kind)
        if "VibrateCmd" in messages:
            found.add("vibration")
        if "RotateCmd" in messages:
            found.add("rotation")
        if "LinearCmd" in messages:
            found.add("linear")
        return [k for k in ("vibration", "suction", "rotation", "linear") if k in found]

    def _active(self) -> dict[str, Any]:
        if self._active_index is None or self._active_index not in self._devices:
            raise AdapterError("尚未连接 Intiface 设备", "device_not_connected")
        return self._devices[self._active_index]

    def _feature_indexes(self, kind: str, dev: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        messages = dev["messages"]
        scalar = messages.get("ScalarCmd")
        if isinstance(scalar, list):
            feats = []
            for i, f in enumerate(scalar):
                if isinstance(f, dict) and self._ACTUATOR_TO_KIND.get(str(f.get("ActuatorType", "")).lower()) == kind:
                    feat = dict(f)
                    feat.setdefault("Index", i)
                    feats.append(feat)
            if feats:
                return "ScalarCmd", feats
        if kind == "vibration" and "VibrateCmd" in messages:
            feats = messages.get("VibrateCmd")
            count = len(feats) if isinstance(feats, list) and feats else 1
            return "VibrateCmd", [{"Index": i} for i in range(count)]
        if kind == "rotation" and "RotateCmd" in messages:
            feats = messages.get("RotateCmd")
            count = len(feats) if isinstance(feats, list) and feats else 1
            return "RotateCmd", [{"Index": i} for i in range(count)]
        if kind == "linear" and "LinearCmd" in messages:
            feats = messages.get("LinearCmd")
            count = len(feats) if isinstance(feats, list) and feats else 1
            return "LinearCmd", [{"Index": i} for i in range(count)]
        raise AdapterError(f"设备不支持 {kind}", "unsupported_capability")

    # -- DeviceAdapter -----------------------------------------------------
    def scan(self) -> list[dict[str, Any]]:
        self._open()
        assert self._transport is not None
        if self._active_index is None:
            self._devices.clear()
        try:
            self._request("RequestDeviceList", {})
        except AdapterError:
            raise
        mid = self._send("StartScanning", {})
        saw_ok = False
        deadline = time.monotonic() + self.scan_seconds
        while time.monotonic() < deadline:
            remaining = max(0.01, deadline - time.monotonic())
            try:
                reply = self._transport.recv_json(min(0.2, remaining))
            except TimeoutError:
                continue
            except Exception as exc:
                self._close_transport()
                raise AdapterError("扫描时 Intiface 连接断开，请重试", "device_not_connected") from exc
            if not isinstance(reply, dict):
                continue
            if self._handle_event(reply):
                continue
            if reply.get("MessageType") == "Error":
                msg = reply.get("Message") if isinstance(reply.get("Message"), dict) else {}
                try:
                    self._request("StopScanning", {}, timeout=1.0)
                except AdapterError:
                    pass
                raise AdapterError(f"Intiface 扫描错误：{msg.get('ErrorMessage', '')}", "invalid_command")
            if reply.get("Id") == mid:
                saw_ok = True
        try:
            self._request("StopScanning", {}, timeout=1.0)
        except AdapterError:
            pass
        if not saw_ok:
            # 不同版本可能不回复 Ok；设备列表仍以 DeviceAdded/DeviceList 为准。
            pass
        try:
            self._request("RequestDeviceList", {}, timeout=1.0)
        except AdapterError:
            pass
        return [dict(dev["public"]) for idx, dev in sorted(self._devices.items())]

    def connect(self, device_id: str) -> dict[str, Any]:
        if not device_id.startswith("intiface:"):
            raise AdapterError(f"未知 Intiface 设备 ID: {device_id}", "invalid_command")
        try:
            idx = int(device_id.split(":", 1)[1])
        except ValueError as exc:
            raise AdapterError(f"未知 Intiface 设备 ID: {device_id}", "invalid_command") from exc
        if self._active_index is not None:
            if self._active_index != idx:
                raise AdapterError("已连接另一个 Intiface 设备，请先断开", "invalid_command")
        if idx not in self._devices:
            self._open()
            self._request("RequestDeviceList", {})
        if idx not in self._devices:
            raise AdapterError("Intiface 中找不到这台设备，请重新扫描", "device_not_connected")
        info = dict(self._devices[idx]["public"])
        self._active_index = idx
        self._outputs = {kind: 0 for kind in info.get("kinds", [])}
        return info

    def disconnect(self) -> None:
        if self._active_index is not None and self._transport_connected:
            try:
                self.stop_all()
            except AdapterError:
                pass
        self._active_index = None
        self._outputs = {}

    def _send_actuator(self, kind: str, level: int, duration_ms: int) -> None:
        idx = self._active_index
        dev = self._active()
        cmd, feats = self._feature_indexes(kind, dev)
        value = max(0.0, min(1.0, level / 100.0))
        if cmd == "ScalarCmd":
            msg = {
                "Scalars": [
                    {
                        "Index": int(f.get("Index", i)),
                        "Scalar": value,
                        "ActuatorType": str(f.get("ActuatorType", "")),
                    }
                    for i, f in enumerate(feats)
                ]
            }
        elif cmd == "VibrateCmd":
            msg = {"Speeds": [{"Index": int(f.get("Index", i)), "Speed": value} for i, f in enumerate(feats)]}
        elif cmd == "RotateCmd":
            msg = {
                "Rotations": [
                    {"Index": int(f.get("Index", i)), "Speed": value, "Clockwise": True}
                    for i, f in enumerate(feats)
                ]
            }
        else:
            msg = {
                "Vectors": [
                    {
                        "Index": int(f.get("Index", i)),
                        "Duration": max(0, int(duration_ms)),
                        "Position": value,
                    }
                    for i, f in enumerate(feats)
                ]
            }
        assert idx is not None
        self._request(cmd, msg, device_index=idx)
        if not self.is_alive():
            raise AdapterError(self._fault or "Intiface 设备已断开", "device_not_connected")

    def apply(self, kind: str, level: int, duration_ms: int) -> None:
        if self._active_index is None:
            raise AdapterError("尚未连接 Intiface 设备", "device_not_connected")
        dev = self._active()
        if kind not in dev["public"]["kinds"]:
            raise AdapterError(f"设备不支持 {kind}", "unsupported_capability")
        self._send_actuator(kind, level, duration_ms)
        self._outputs[kind] = level

    def zero(self, kind: str) -> None:
        if self._active_index is None:
            raise AdapterError("尚未连接 Intiface 设备", "device_not_connected")
        dev = self._active()
        if kind not in dev["public"]["kinds"]:
            raise AdapterError(f"设备不支持 {kind}", "unsupported_capability")
        self._send_actuator(kind, 0, 0)
        self._outputs[kind] = 0

    def get_outputs(self) -> dict[str, int]:
        return dict(self._outputs)

    def stop_all(self) -> None:
        if self._active_index is None:
            return
        idx = self._active_index
        self._request("StopDeviceCmd", {}, device_index=idx)
        if not self.is_alive():
            raise AdapterError(self._fault or "Intiface 设备已断开", "device_not_connected")
        self._outputs = {kind: 0 for kind in self._outputs}

    def close(self) -> None:
        if self._transport_connected:
            try:
                self.stop_all()
            except Exception:
                pass
        self._active_index = None
        self._outputs = {}
        self._fault = None
        self._close_transport()


# ---------------------------------------------------------------------------
# DK-PTPRO 原生 BLE
# ---------------------------------------------------------------------------

DK_SERVICE = "0000ffac-0000-1000-8000-00805f9b34fb"
DK_TX = "0000ffb5-0000-1000-8000-00805f9b34fb"
DK_ACTION = "0000ffb7-0000-1000-8000-00805f9b34fb"
DK_NOTIFY = "0000ffb8-0000-1000-8000-00805f9b34fb"


class DkPtproTransport(Protocol):
    def scan(self, timeout: float) -> list[dict[str, Any]]: ...
    def connect(self, address: str) -> None: ...
    def disconnect(self) -> None: ...
    def write(self, char_uuid: str, data: bytes, response: bool) -> None: ...
    def start_notify(self, char_uuid: str, callback: Callable[[bytes], None]) -> None: ...
    def services(self) -> set[str]: ...


class _BleakTransport:
    """真实 BLE 传输，只有真正使用 DK-PTPRO 适配器时才导入 bleak。"""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._client: Any = None

    def _run(self, coro: Any, timeout: float = 20.0) -> Any:
        assert self._loop is not None
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return fut.result(timeout=timeout)
        except Exception:
            fut.cancel()
            raise

    def _ensure_loop(self) -> None:
        if self._loop is not None:
            return
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True, name="chunfeng-ble")
        thread.start()
        self._loop = loop
        self._thread = thread

    def scan(self, timeout: float) -> list[dict[str, Any]]:
        try:
            from bleak import BleakScanner
        except ImportError as exc:
            raise OSError("未安装 bleak：请先在 Python 环境中执行 pip install bleak，才能使用 DK-PTPRO 原生 BLE 适配") from exc

        async def run() -> list[dict[str, Any]]:
            found = await BleakScanner.discover(timeout=timeout, return_adv=True)
            items: list[dict[str, Any]] = []
            for addr, pair in found.items():
                try:
                    dev, adv = pair
                except Exception:
                    dev, adv = pair, None
                uuids: list[str] = []
                meta = getattr(dev, "metadata", None) or {}
                if isinstance(meta, dict):
                    raw_uuids = meta.get("uuids") or []
                    if raw_uuids:
                        uuids = [str(u).lower() for u in raw_uuids]
                if not uuids and adv is not None:
                    uuids = [str(u).lower() for u in (getattr(adv, "service_uuids", None) or [])]
                items.append(
                    {
                        "address": str(getattr(dev, "address", addr)),
                        "name": str(getattr(dev, "name", None) or getattr(adv, "local_name", None) or ""),
                        "rssi": getattr(adv, "rssi", None) if adv is not None else None,
                        "service_uuids": uuids,
                    }
                )
            return items

        return asyncio.run(run())

    def connect(self, address: str) -> None:
        try:
            from bleak import BleakClient
        except ImportError as exc:
            raise OSError("未安装 bleak：请先在 Python 环境中执行 pip install bleak，才能使用 DK-PTPRO 原生 BLE 适配") from exc
        self._ensure_loop()

        async def run() -> Any:
            client = BleakClient(address, timeout=15.0)
            try:
                await client.connect()
            except BaseException:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                raise
            return client

        self._client = self._run(run(), timeout=25.0)

    def disconnect(self) -> None:
        client, self._client = self._client, None
        if client is not None and self._loop is not None:
            try:
                self._run(client.disconnect(), timeout=10.0)
            except Exception:
                pass

    def write(self, char_uuid: str, data: bytes, response: bool) -> None:
        if self._client is None:
            raise OSError("BLE not connected")

        async def run() -> None:
            await self._client.write_gatt_char(char_uuid, data, response=response)

        self._run(run(), timeout=10.0)

    def start_notify(self, char_uuid: str, callback: Callable[[bytes], None]) -> None:
        if self._client is None:
            raise OSError("BLE not connected")

        def _cb(sender: Any, data: Any) -> None:
            callback(bytes(data))

        async def run() -> None:
            await self._client.start_notify(char_uuid, _cb)

        self._run(run(), timeout=10.0)

    def services(self) -> set[str]:
        client = self._client
        uuids: set[str] = set()
        if client is None:
            return uuids
        services = getattr(client, "services", None)
        try:
            for service in services or []:
                uuids.add(str(service.uuid).lower())
                for char in getattr(service, "characteristics", []) or []:
                    uuids.add(str(char.uuid).lower())
        except Exception:
            pass
        return uuids


class DkPtproAdapter(DeviceAdapter):
    """DK-PTPRO / 春风真机 BLE 协议原生适配器（12/05 验证过的帧格式）。"""

    backend = "dk-ptpro"

    def __init__(
        self,
        transport: DkPtproTransport | None = None,
        scan_seconds: float = 10.0,
        heartbeat_seconds: float = 2.0,
    ) -> None:
        self.scan_seconds = scan_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self._transport = transport if transport is not None else _BleakTransport()
        self._discovered: dict[str, dict[str, Any]] = {}
        self._info: dict[str, Any] | None = None
        self._outputs: dict[str, int] = {}
        self._msg_id = 0
        self._io_lock = threading.Lock()
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self.last_notification: bytes | None = None
        self._fault: str | None = None

    def is_alive(self) -> bool:
        return self._info is not None and self._fault is None

    def loss_reason(self) -> str | None:
        return self._fault

    # -- 帧与写入 ---------------------------------------------------------
    @staticmethod
    def _frame(msg_id: int, payload: bytes) -> bytes:
        body = bytes(payload)
        return (
            bytes((msg_id & 0x0F or 15, 0x02, 0x00, len(body) + 1))
            + body
            + bytes(((-sum(body)) & 0xFF,))
        )

    def _next_frame(self, payload: bytes) -> bytes:
        self._msg_id = (self._msg_id % 15) + 1
        return self._frame(self._msg_id, payload)

    def _write_payload(self, payload: bytes, response: bool = False) -> None:
        char = DK_TX if response else DK_ACTION
        with self._io_lock:
            if self._info is None:
                raise AdapterError("尚未连接 DK-PTPRO 设备", "device_not_connected")
            if self._fault is not None:
                raise AdapterError(self._fault, "device_not_connected")
            try:
                self._transport.write(char, self._next_frame(payload), response)
            except Exception as exc:
                self._fault = "BLE 写入失败：设备可能已断开、超出广播/待机窗口或被其它程序占用"
                self._heartbeat_stop.set()
                raise AdapterError(
                    self._fault,
                    "device_not_connected",
                ) from exc

    def _on_notify(self, data: bytes) -> None:
        self.last_notification = bytes(data)

    def _heartbeat_loop(self) -> None:
        while not self._heartbeat_stop.wait(self.heartbeat_seconds):
            try:
                self._write_payload(bytes((0xEF, 0x01)), response=True)
            except AdapterError:
                if self._fault is None:
                    self._fault = "DK-PTPRO 心跳写入失败，设备已断开"
                self._heartbeat_stop.set()
                break

    # -- DeviceAdapter -----------------------------------------------------
    def scan(self) -> list[dict[str, Any]]:
        try:
            raw = self._transport.scan(self.scan_seconds)
        except AdapterError:
            raise
        except Exception as exc:
            detail = str(exc)
            lower = detail.lower()
            if isinstance(exc, PermissionError) or "access is denied" in lower or "permission" in lower:
                message = "蓝牙权限被拒绝或蓝牙未开启：请在 Windows 设置中打开蓝牙、允许应用访问蓝牙后重试"
            elif "not available" in lower or "turned off" in lower or "disabled" in lower:
                message = "系统蓝牙未开启或不可用：请打开 Windows 蓝牙后重试"
            elif "in progress" in lower or "busy" in lower:
                message = "蓝牙适配器正被其他程序占用：请关闭其他正在使用蓝牙的程序后重试"
            else:
                message = f"BLE 扫描失败：{detail}。请确认系统蓝牙已打开、设备已开机后重试"
            raise AdapterError(
                message,
                "unsupported_capability",
            ) from exc
        items: list[dict[str, Any]] = []
        for entry in raw or []:
            if not isinstance(entry, dict):
                continue
            address = str(entry.get("address") or "").strip()
            if not address:
                continue
            name = str(entry.get("name") or "")
            uuids = [str(u).lower() for u in (entry.get("service_uuids") or [])]
            if name.casefold() != "dk-ptpro" and DK_SERVICE not in uuids:
                continue
            public = {
                "id": address,
                "name": name or "DK-PTPRO",
                "backend": "dk-ptpro",
                "kinds": ["vibration", "suction"],
                "battery": None,
                "rssi": entry.get("rssi"),
            }
            self._discovered[address] = public
            items.append(public)
        return items

    def connect(self, device_id: str) -> dict[str, Any]:
        if self._info is not None:
            if self._info["id"] == device_id:
                return dict(self._info, kinds=list(self._info["kinds"]))
            raise AdapterError("已连接另一个 DK-PTPRO 设备，请先断开", "invalid_command")
        info = self._discovered.get(device_id)
        if info is None:
            # 允许直接连接连接过的历史地址，不必每次都重新扫描。
            # 只放行标准 BLE 地址；连接成功后仍会严格校验设备服务 UUID 与协议帧。
            parts = device_id.split(":")
            is_mac = len(parts) == 6 and all(
                len(part) == 2 and all(ch in "0123456789abcdefABCDEF" for ch in part)
                for part in parts
            )
            if not is_mac:
                raise AdapterError("请先扫描并选择 DK-PTPRO 设备", "device_not_connected")
            info = {
                "id": device_id,
                "name": "DK-PTPRO",
                "backend": "dk-ptpro",
                "kinds": ["vibration", "suction"],
                "battery": None,
                "rssi": None,
            }
        self._fault = None
        try:
            self._transport.connect(device_id)
        except Exception as exc:
            raise AdapterError(
                "连接 DK-PTPRO 失败：请确认设备已开机、仍在 5 分钟广播窗口内、没有在充电或被手机/其它程序占用",
                "device_not_connected",
            ) from exc
        services: set[str] = set()
        try:
            services = {str(u).lower() for u in (self._transport.services() or set())}
        except Exception:
            services = set()
        if DK_SERVICE not in services or DK_TX not in services or DK_ACTION not in services or DK_NOTIFY not in services:
            try:
                self._transport.disconnect()
            except Exception:
                pass
            raise AdapterError("该 BLE 设备不是已支持的 DK-PTPRO 协议/服务不匹配", "unsupported_capability")
        try:
            self._transport.start_notify(DK_NOTIFY, self._on_notify)
            self._info = dict(info, kinds=list(info["kinds"]))
            self._discovered[device_id] = dict(self._info)
            self._fault = None
            self._outputs = {kind: 0 for kind in self._info["kinds"]}
            self._write_payload(bytes((0xEF, 0x01)), response=True)
            self._write_payload(bytes((0xEF, 0x01)), response=True)
        except Exception as exc:
            self._info = None
            try:
                self._transport.disconnect()
            except Exception:
                pass
            if isinstance(exc, AdapterError):
                raise
            raise AdapterError(f"初始化 DK-PTPRO 连接失败：{exc}", "device_not_connected") from exc
        self._heartbeat_stop.clear()
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, daemon=True, name="chunfeng-dk-heartbeat"
        )
        self._heartbeat_thread.start()
        return dict(self._info, kinds=list(self._info["kinds"]))

    def disconnect(self) -> None:
        self._heartbeat_stop.set()
        if self._info is not None:
            try:
                self.stop_all()
            except AdapterError:
                pass
        try:
            self._transport.disconnect()
        except Exception:
            pass
        self._info = None
        self._outputs = {}
        self._fault = None

    def apply(self, kind: str, level: int, duration_ms: int) -> None:
        if self._info is None:
            raise AdapterError("尚未连接 DK-PTPRO 设备", "device_not_connected")
        if kind == "vibration":
            payload = bytes((0x07, 0x01, 0x09, max(0, min(100, int(level)))))
        elif kind == "suction":
            payload = bytes((0x10, 0x01, 0x12, max(0, min(100, int(level)))))
        else:
            raise AdapterError(f"DK-PTPRO 不支持 {kind}", "unsupported_capability")
        self._write_payload(payload, response=False)
        self._outputs[kind] = level

    def zero(self, kind: str) -> None:
        if self._info is None:
            raise AdapterError("尚未连接 DK-PTPRO 设备", "device_not_connected")
        if kind == "vibration":
            self._write_payload(bytes((0x07, 0x00, 0x09, 0x00)), response=False)
            self._outputs["vibration"] = 0
        elif kind == "suction":
            # 吮吸是单次动作；单通道停止帧沿用协议位，真机需复核，失败时 stop_all 仍是硬兜底。
            self._write_payload(bytes((0x10, 0x00, 0x12, 0x00)), response=False)
            self._outputs["suction"] = 0
        else:
            raise AdapterError(f"DK-PTPRO 不支持 {kind}", "unsupported_capability")

    def get_outputs(self) -> dict[str, int]:
        return dict(self._outputs)

    def stop_all(self) -> None:
        if self._info is None:
            return
        self._write_payload(bytes((0x07, 0x00, 0x10, 0x00, 0x09, 0x00, 0x12, 0x00)), response=False)
        self._outputs = {kind: 0 for kind in self._outputs}

    def close(self) -> None:
        self._heartbeat_stop.set()
        try:
            self.stop_all()
        except Exception:
            pass
        try:
            self._transport.disconnect()
        except Exception:
            pass
        self._info = None
        self._outputs = {}
        self._fault = None


BUILTIN_BACKENDS: dict[str, str] = {
    "mock": "Mock 虚拟设备",
    "intiface": "Intiface Central（通用）",
    "dk-ptpro": "DK-PTPRO 直连（本机蓝牙）",
}
_BACKEND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")


def custom_adapter_dirs() -> list[Path]:
    """本地自定义适配器目录：环境变量优先，随后是项目 custom_adapters/。"""
    dirs: list[Path] = []
    raw = os.environ.get("CHUNFENG_ADAPTER_DIR", "")
    for item in raw.split(os.pathsep):
        if item.strip():
            dirs.append(Path(item).expanduser())
    project_dir = Path(__file__).resolve().parents[1] / "custom_adapters"
    if project_dir not in dirs:
        dirs.append(project_dir)
    return dirs


def _load_adapter_module(path: Path) -> Any:
    name = f"_chunfeng_adapter_{re.sub(r'[^0-9a-zA-Z_]', '_', path.stem)}_{hash(str(path.resolve())) & 0xffffffff:x}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"无法加载适配器文件：{path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def discover_custom_backends() -> dict[str, dict[str, Any]]:
    """发现本地适配器；模块需声明 BACKEND、可选 LABEL 和 create()。"""
    found: dict[str, dict[str, Any]] = {}
    for directory in custom_adapter_dirs():
        try:
            files = sorted(directory.glob("*.py"))
        except OSError:
            continue
        for path in files:
            if path.name.startswith("_"):
                continue
            try:
                module = _load_adapter_module(path)
                backend = str(getattr(module, "BACKEND", "") or "").strip()
                if not _BACKEND_RE.fullmatch(backend) or backend in BUILTIN_BACKENDS:
                    continue
                if not callable(getattr(module, "create", None)):
                    continue
                label = str(getattr(module, "LABEL", "") or backend).strip()[:60] or backend
                found.setdefault(backend, {"label": label, "path": str(path), "module": module})
            except Exception:
                # 单个坏适配器不能拖垮整个设备层；它会出现在自定义适配器加载失败提示里。
                continue
    return found


def available_backends() -> dict[str, str]:
    """返回给 UI/设置用的后端清单（内置 + 本地自定义）。"""
    result = dict(BUILTIN_BACKENDS)
    for backend, info in discover_custom_backends().items():
        result[backend] = f"{info['label']}（自定义）"
    return result


def create_adapter(backend: str) -> DeviceAdapter:
    if backend == "mock":
        return MockAdapter()
    if backend == "intiface":
        return IntifaceAdapter()
    if backend == "dk-ptpro":
        return DkPtproAdapter()
    info = discover_custom_backends().get(backend)
    if info is None:
        raise ValueError(f"unknown backend: {backend}")
    try:
        adapter = info["module"].create()
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"自定义适配器 {backend} 创建失败：{exc}") from exc
    if not isinstance(adapter, DeviceAdapter):
        raise ValueError(f"自定义适配器 {backend} 的 create() 必须返回 DeviceAdapter 实例")
    if not getattr(adapter, "backend", None):
        adapter.backend = backend
    return adapter
