"""本机核心到设备守护子进程的桥（stdio JSON Lines）。

核心把 ``python -m chunfeng_device --backend ...`` 作为子进程拉起，所有真正的
BLE/Intiface 操作都在守护进程中完成；本模块只负责信封收发、心跳与请求关联。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable


class DeviceClientError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class DeviceClient:
    def __init__(
        self,
        backend: str,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        *,
        cwd: str | Path | None = None,
        python: str | None = None,
        heartbeat_seconds: float = 0.5,
    ) -> None:
        self.backend = backend
        self.on_event = on_event
        self.cwd = str(cwd or Path(__file__).resolve().parents[1])
        self.python = python or sys.executable
        self.heartbeat_seconds = heartbeat_seconds
        self.process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._heartbeat: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._write_lock = threading.Lock()
        self._request_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[str, Any] | None = None
        self._id_counter = 0
        self._closing = False
        self._stop_heartbeat = threading.Event()
        self.ready = False
        self.running = False
        self.stderr_tail: list[str] = []

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self.running:
            return
        env = dict(os.environ)
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = self.cwd + (os.pathsep + existing if existing else "")
        try:
            self.process = subprocess.Popen(
                [self.python, "-m", "chunfeng_device", "--backend", self.backend],
                cwd=self.cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            raise DeviceClientError("internal_error", f"无法启动设备后台: {exc}") from exc
        self._closing = False
        self.running = True
        self._reader = threading.Thread(target=self._reader_loop, name="chunfeng-device-reader", daemon=True)
        self._reader.start()
        self._stderr_thread = threading.Thread(target=self._stderr_loop, name="chunfeng-device-stderr", daemon=True)
        self._stderr_thread.start()
        try:
            msg = self.request("hello", {}, expect={"ready"}, timeout=5.0)
        except Exception:
            self.close()
            raise
        if msg.get("type") == "error":
            payload = msg.get("payload") or {}
            raise DeviceClientError(str(payload.get("code") or "internal_error"), str(payload.get("message") or "设备后台握手失败"))
        self.ready = True
        self._stop_heartbeat.clear()
        self._heartbeat = threading.Thread(target=self._heartbeat_loop, name="chunfeng-device-heartbeat", daemon=True)
        self._heartbeat.start()

    def close(self) -> None:
        self._closing = True
        self._stop_heartbeat.set()
        proc = self.process
        if proc is not None and proc.poll() is None:
            try:
                self._write_env("shutdown", {})
            except Exception:
                pass
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        for stream in (proc.stdout if proc else None, proc.stderr if proc else None):
            try:
                stream.close()
            except Exception:
                pass
        self.running = False
        self.ready = False
        self.process = None

    # ------------------------------------------------------------------ 行读写
    def _stderr_loop(self) -> None:
        proc = self.process
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                self.stderr_tail.append(line.rstrip())
                if len(self.stderr_tail) > 30:
                    self.stderr_tail.pop(0)
        except Exception:
            return

    def _reader_loop(self) -> None:
        proc = self.process
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                self._deliver(msg)
        except Exception:
            pass
        finally:
            self._fail_pending("device_not_connected", "设备后台进程已退出")
            self.running = False
            if not self._closing and self.on_event is not None:
                try:
                    self.on_event(
                        {
                            "v": 1,
                            "type": "error",
                            "id": "client-eof",
                            "ts": int(time.time() * 1000),
                            "payload": {"code": "device_not_connected", "message": "设备后台进程已退出"},
                        }
                    )
                    self.on_event(
                        {
                            "v": 1,
                            "type": "device.state",
                            "id": "client-eof-state",
                            "ts": int(time.time() * 1000),
                            "payload": {
                                "connected": False,
                                "id": None,
                                "name": None,
                                "kinds": [],
                                "battery": None,
                                "outputs": {},
                                "armed": False,
                                "last_error": "设备后台进程已退出",
                            },
                        }
                    )
                except Exception:
                    pass

    def _deliver(self, msg: dict[str, Any]) -> None:
        with self._pending_lock:
            pending = self._pending
            matched = False
            if pending is not None and msg.get("reply_to") == pending["id"]:
                # 只有明确 reply_to 本次请求的信封才能唤醒等待方；
                # 主动推送（到期/看门狗/失联的 device.state）一律只走 on_event。
                pending["msg"] = msg
                pending["event"].set()
                self._pending = None
                matched = True
        if self.on_event is not None:
            try:
                self.on_event(msg)
            except Exception:
                pass
        _ = matched

    def _fail_pending(self, code: str, message: str) -> None:
        with self._pending_lock:
            pending = self._pending
            if pending is not None:
                pending["msg"] = {
                    "v": 1,
                    "type": "error",
                    "id": "client-error",
                    "ts": int(time.time() * 1000),
                    "payload": {"code": code, "message": message},
                }
                pending["event"].set()
                self._pending = None

    def _next_id(self) -> str:
        self._id_counter += 1
        return f"m4-{self._id_counter}"

    def _write_env(self, mtype: str, payload: dict[str, Any], msg_id: str | None = None) -> str:
        proc = self.process
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise DeviceClientError("device_not_connected", "设备后台未运行")
        mid = msg_id or self._next_id()
        env = {
            "v": 1,
            "type": mtype,
            "id": mid,
            "ts": int(time.time() * 1000),
            "payload": payload,
        }
        line = json.dumps(env, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._write_lock:
            proc.stdin.write(line)
            proc.stdin.flush()
        return mid

    # ------------------------------------------------------------------ 请求/事件
    def request(
        self,
        mtype: str,
        payload: dict[str, Any],
        *,
        expect: set[str] | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        expect = expect or set()
        with self._request_lock:
            mid = self._next_id()
            waiter = {"id": mid, "event": threading.Event(), "expect": set(expect), "msg": None}
            with self._pending_lock:
                self._pending = waiter
            try:
                self._write_env(mtype, payload, mid)
            except Exception as exc:
                with self._pending_lock:
                    if self._pending is waiter:
                        self._pending = None
                if isinstance(exc, DeviceClientError):
                    raise
                raise DeviceClientError("device_not_connected", str(exc)) from exc
            if not waiter["event"].wait(timeout):
                with self._pending_lock:
                    if self._pending is waiter:
                        self._pending = None
                raise DeviceClientError("internal_error", "设备后台无响应（超时）")
            msg = waiter["msg"]
            if not isinstance(msg, dict):
                raise DeviceClientError("internal_error", "设备后台返回异常")
            if msg.get("type") == "error":
                payload = msg.get("payload") or {}
                exc = DeviceClientError(
                    str(payload.get("code") or "internal_error"),
                    str(payload.get("message") or "设备后台返回错误"),
                )
                if not self.ready:
                    self.close()
                raise exc
            if expect and msg.get("type") not in expect:
                raise DeviceClientError("internal_error", "设备后台返回了意外的消息类型")
            return msg

    def send(self, mtype: str, payload: dict[str, Any]) -> None:
        try:
            self._write_env(mtype, payload)
        except DeviceClientError:
            raise
        except Exception as exc:
            raise DeviceClientError("device_not_connected", f"写入设备后台失败: {exc}") from exc

    def scan(self) -> list[dict[str, Any]]:
        msg = self.request("scan", {}, expect={"device.list"}, timeout=30.0)
        payload = msg.get("payload") or {}
        devices = payload.get("devices")
        return list(devices) if isinstance(devices, list) else []

    def connect(self, device_id: str) -> dict[str, Any]:
        msg = self.request("connect", {"device_id": device_id}, expect={"device.state"}, timeout=25.0)
        return msg.get("payload") or {}

    def disconnect(self) -> dict[str, Any]:
        msg = self.request("disconnect", {}, expect={"device.state"}, timeout=8.0)
        return msg.get("payload") or {}

    def arm(self) -> None:
        self.send("heartbeat", {})
        self.send("arm", {})

    def set_command(self, kind: str, level: int, duration_ms: int) -> None:
        self.send("heartbeat", {})
        self.send("set", {"kind": kind, "level": int(level), "duration_ms": int(duration_ms)})

    def stop_all(self, reason: str = "system") -> None:
        self.send("stop_all", {"reason": reason})

    def _heartbeat_loop(self) -> None:
        while not self._stop_heartbeat.wait(self.heartbeat_seconds):
            if self._closing or not self.running:
                return
            try:
                self.send("heartbeat", {})
            except Exception:
                return

    def status(self) -> dict[str, Any]:
        proc = self.process
        return {
            "backend": self.backend,
            "running": bool(self.running and proc is not None and proc.poll() is None),
            "ready": bool(self.ready),
            "pid": proc.pid if proc is not None else None,
            "stderr_tail": self.stderr_tail[-10:],
        }
