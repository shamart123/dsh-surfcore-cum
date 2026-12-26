#!/usr/bin/env python3
"""Single-machine acceptance check for the DSH Spring plugin.

Runs against an ALREADY running service (normally started by the DSH plugin).
Checks the live process/runtime, first-run age gate/settings, SurfCore binding,
Mock manual start -> device output -> button stop -> zero, and package hygiene.
Exit code 0 only when every requested check passes.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class CheckFailure(RuntimeError):
    pass


class WSClient:
    """Minimal RFC6455 text client (same wire protocol as the project tests)."""

    def __init__(self, host: str, port: int):
        self.sock = socket.create_connection((host, port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /ws HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CheckFailure("WebSocket handshake closed")
            buf += chunk
        head, self.buffer = buf.split(b"\r\n\r\n", 1)
        if b"101 Switching Protocols" not in head:
            raise CheckFailure(f"WebSocket handshake failed: {head!r}")

    def _read_exact(self, n: int) -> bytes:
        while len(self.buffer) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CheckFailure("WebSocket closed by server")
            self.buffer += chunk
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def send_json(self, obj: dict) -> None:
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", len(payload)))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", len(payload)))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def http_json(url: str, timeout: float = 5.0, body: dict | None = None) -> dict:
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise CheckFailure(f"HTTP {exc.code} {url}: {detail}") from exc
    except Exception as exc:  # noqa: BLE001
        raise CheckFailure(f"request failed {url}: {exc}") from exc


def http_text(url: str, timeout: float = 5.0) -> str:
    try:
        with urlopen(url, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        raise CheckFailure(f"request failed {url}: {exc}") from exc


def wait_for_state(base: str, predicate, timeout: float, label: str) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = http_json(base + "/api/state")
        if predicate(last):
            return last
        time.sleep(0.25)
    summary = {}
    if isinstance(last, dict):
        summary = {
            "state": (last.get("actual") or {}).get("state"),
            "owner": (last.get("actual") or {}).get("control_owner"),
            "device": last.get("device"),
            "stop": (last.get("snapshot") or {}).get("stop"),
        }
    raise CheckFailure(f"timed out waiting for {label}; last={json.dumps(summary, ensure_ascii=False)}")


def listener_info(port: int) -> dict:
    ps = (
        "$ErrorActionPreference='Stop';"
        f"$c=Get-NetTCPConnection -LocalPort {int(port)} -State Listen -ErrorAction Stop | Select-Object -First 1;"
        "$p=Get-CimInstance Win32_Process -Filter (\"ProcessId=\"+$c.OwningProcess);"
        "[pscustomobject]@{pid=[int]$c.OwningProcess;exe=[string]$p.ExecutablePath;cmd=[string]$p.CommandLine}"
        "|ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise CheckFailure(f"could not inspect listener on {port}: {proc.stderr.strip()}")
    try:
        return json.loads(proc.stdout.strip())
    except Exception as exc:  # noqa: BLE001
        raise CheckFailure(f"bad listener info: {proc.stdout!r}") from exc


def same_path(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except Exception:  # noqa: BLE001
        return False


def check_package(package_dir: Path) -> list[str]:
    problems: list[str] = []
    if not package_dir.is_dir():
        return [f"package dir missing: {package_dir}"]
    required = ["package.json", "index.js", "client.js", "cordis.patch.yml",
                "LICENSE", "PRIVACY.md", "THIRD-PARTY-NOTICES.md", "README.md",
                "app/chunfeng_m5/__init__.py", "runtime/python/python.exe"]
    for rel in required:
        if not (package_dir / rel).exists():
            problems.append(f"package missing required file: {rel}")
    if (package_dir / "app" / "data").exists():
        problems.append("package contains app/data (should be empty on first install)")
    for path in package_dir.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(package_dir).as_posix()
        if rel.startswith("runtime/"):
            continue
        if path.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".log"}:
            problems.append(f"package contains runtime data/log file: {rel}")
            continue
        if path.stat().st_size <= 2_000_000 and path.suffix.lower() in {
            ".md", ".txt", ".json", ".js", ".yml", ".yaml", ".html", ".py", ".svg", ".css"
        }:
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if re.search(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+", text, re.IGNORECASE):
                problems.append(f"package contains a personal absolute path: {rel}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--wait", type=float, default=20.0)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--expect-python", default="")
    parser.add_argument("--plugin-log", default="")
    parser.add_argument("--package-dir", default="")
    parser.add_argument("--require-spawn-log", action="store_true")
    parser.add_argument("--skip-surfcore", action="store_true")
    parser.add_argument("--skip-device", action="store_true")
    parser.add_argument("--no-confirm-age", action="store_true")
    args = parser.parse_args()

    base = f"http://{args.host}:{args.port}"
    results: list[tuple[str, str, str]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        results.append((name, "PASS" if ok else "FAIL", detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    def require(name: str, detail: str, ok: bool) -> None:
        record(name, ok, detail)
        if not ok:
            raise CheckFailure(f"{name}: {detail}")

    try:
        # 1. service comes up
        deadline = time.time() + args.wait
        last_err = ""
        while time.time() < deadline:
            try:
                state = http_json(base + "/api/state")
                if state.get("snapshot", {}).get("device") is not None:
                    break
            except CheckFailure as exc:
                last_err = str(exc)
            time.sleep(0.5)
        else:
            raise CheckFailure(f"service did not become healthy at {base}: {last_err}")
        record("service_health", True, f"{base}/api/state reachable")

        # 2. browser page + first-run age gate markers
        html = http_text(base + "/")
        age_markers = all(x in html for x in ('id="ageGate"', "我已年满 18 周岁", 'id="setDeviceBackend"'))
        record("first_run_age_gate_markup", age_markers, "ageGate, 18+ confirm button and device selector present in page")
        require("page_title", "title contains 春风·伴侣", "春风·伴侣" in html)

        # 3. first-run settings and safety caps
        settings_payload = http_json(base + "/api/settings")
        settings = settings_payload.get("settings") or {}
        caps = settings_payload.get("caps") or {}
        age_before = bool(settings.get("age_confirmed"))
        record("first_run_age_unconfirmed", not age_before, f"age_confirmed before confirmation={age_before}")
        record("device_selection_default", settings_payload.get("device_backend") == "mock",
               f"device_backend={settings_payload.get('device_backend')!r} (clean install should be mock)")
        expected_caps = {"max_level": 20, "max_command_ms": 3000, "min_interval_ms": 700,
                         "watchdog_ms": 2000, "cooldown_ms": 0}
        record("safety_caps", all(caps.get(k) == v for k, v in expected_caps.items()),
               "caps=" + json.dumps({k: caps.get(k) for k in expected_caps}, ensure_ascii=False))
        if not args.skip_surfcore:
            brain = settings_payload.get("brain") or {}
            record("surfcore_binding", brain.get("source") == "surfcore",
                   f"brain.source={brain.get('source')!r} provider={brain.get('provider_id')!r} available={brain.get('available')!r}")
        else:
            record("surfcore_binding", True, "skipped by flag")

        # 4. process/runtime provenance (if required for this run)
        info = listener_info(args.port)
        record("single_listener", bool(info.get("pid")), f"pid={info.get('pid')} listening on {args.port}")
        if args.expect_python:
            require("managed_runtime", f"exe={info.get('exe')} expected={args.expect_python}",
                    same_path(info.get("exe", ""), args.expect_python))
            require("managed_command", info.get("cmd", ""),
                    "chunfeng_m5" in info.get("cmd", "").lower() and f"--port {args.port}" in info.get("cmd", ""))
            record("no_share_mode", "--share" not in info.get("cmd", "").lower(), "command line has no --share")
        if args.plugin_log:
            log_path = Path(args.plugin_log)
            text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
            pid = info.get("pid")
            pat = re.compile(r"\[supervisor\] spawned pid=(\d+) python=([^\s]+) port=(\d+)")
            matches = [m for m in pat.finditer(text) if int(m.group(1)) == int(pid)]
            if args.require_spawn_log:
                require("plugin_spawn_evidence", f"log={log_path} pid={pid}",
                        bool(matches) and same_path(matches[-1].group(2), info.get("exe", "")))
            else:
                record("plugin_spawn_evidence", bool(matches) or not args.require_spawn_log,
                       f"matching spawn log entries={len(matches)}")

        # 5. age confirmation through the real settings endpoint
        if not age_before and not args.no_confirm_age:
            http_json(base + "/api/settings", body={"age_confirmed": True})
            settings_after = http_json(base + "/api/settings").get("settings") or {}
            require("age_confirmation", "age_confirmed persists after POST /api/settings",
                    bool(settings_after.get("age_confirmed")))

        # 6. Mock manual start -> output -> button stop -> zero
        if not args.skip_device:
            require("mock_device_available", f"device={json.dumps(http_json(base + '/api/state').get('device'), ensure_ascii=False)[:300]}",
                    bool(http_json(base + "/api/state").get("device", {}).get("connected")))
            ws = WSClient(args.host, args.port)
            try:
                now_ms = int(time.time() * 1000)
                ws.send_json({"v": 1, "type": "session.start", "id": "accept-start", "ts": now_ms,
                              "payload": {"controller": "manual"}})
                wait_for_state(base, lambda s: (s.get("actual") or {}).get("control_owner") == "manual",
                               8.0, "manual session start")
                record("manual_start", True, "control_owner=manual")
                ws.send_json({"v": 1, "type": "manual.command", "id": "accept-vib", "ts": int(time.time() * 1000),
                              "payload": {"kind": "vibration", "level": 5, "duration_ms": 2200}})
                active = wait_for_state(
                    base,
                    lambda s: int(((s.get("device") or {}).get("outputs") or {}).get("vibration") or 0) > 0
                    or int(((s.get("actual") or {}).get("device_levels") or {}).get("vibration") or 0) > 0,
                    5.0, "Mock vibration output > 0",
                )
                vib = max(int(((active.get("device") or {}).get("outputs") or {}).get("vibration") or 0),
                          int(((active.get("actual") or {}).get("device_levels") or {}).get("vibration") or 0))
                record("manual_vibration_output", vib > 0, f"vibration={vib}")
                ws.send_json({"v": 1, "type": "stop.request", "id": "accept-stop", "ts": int(time.time() * 1000),
                              "payload": {"source": "button"}})
                stopped = wait_for_state(base, lambda s: (s.get("actual") or {}).get("state") == "stopped"
                                         and int(((s.get("device") or {}).get("outputs") or {}).get("vibration") or 0) == 0
                                         and int(((s.get("device") or {}).get("outputs") or {}).get("suction") or 0) == 0,
                                         10.0, "button stop with zero outputs")
                record("button_stop_zeroed", True,
                       "state=stopped outputs=" + json.dumps((stopped.get("device") or {}).get("outputs"), ensure_ascii=False))
            finally:
                ws.close()

        # 7. package hygiene
        if args.package_dir:
            problems = check_package(Path(args.package_dir))
            record("package_hygiene", not problems, "; ".join(problems) if problems else "no missing files, personal paths or runtime data/log files")

        failed = [name for name, status, _ in results if status != "PASS"]
        if failed:
            raise CheckFailure("failed checks: " + ", ".join(failed))
        print("\nACCEPTANCE: PASS")
        return 0
    except CheckFailure as exc:
        print(f"\nACCEPTANCE: FAIL\n{exc}", file=sys.stderr)
        return 1
    finally:
        # print a compact machine-readable tail for the report
        print("\nSUMMARY_JSON=" + json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
