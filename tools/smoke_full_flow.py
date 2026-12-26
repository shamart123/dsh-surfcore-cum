"""对一台测试用春风服务做一次“真人路径”冒烟：年龄确认、聊天、AI 驱动、手动接管、停止、继续聊、断开重连。

用法：先在测试端口启动 `python start_chunfeng.py --port 8791 --db <临时库> --device mock --no-browser`
（Mock 设备会自动连接；本脚本会写入 age_confirmed=true，仅用于测试实例），再运行：
    python tools/smoke_full_flow.py 8791
也可以传 `--expect-clean`，额外确认测试开关和正式安全上限。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_server import WSClient  # noqa: E402


def http_json(port: int, path: str, payload: dict | None = None) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{port}",
        },
        method="GET" if payload is None else "POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"error": body}


def state(port: int) -> dict:
    code, payload = http_json(port, "/api/state")
    assert code == 200, (code, payload)
    return payload


def wait_until(fn, timeout: float = 5.0, interval: float = 0.1):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timeout waiting condition, last={last!r}")


def env(mtype: str, payload: dict, seq: int) -> dict:
    return {"v": 1, "type": mtype, "id": f"flow-{seq}", "ts": int(time.time() * 1000), "payload": payload}


def wait_assistant(ws: WSClient, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        msg = ws.recv_json(max(0.2, deadline - time.time()))
        if msg.get("type") == "message" and msg.get("payload", {}).get("role") == "assistant":
            return msg
        if msg.get("type") == "error":
            raise AssertionError(f"server error: {msg}")
    raise AssertionError("timeout waiting assistant message")


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    expect_clean = "--expect-clean" in sys.argv

    code, settings = http_json(port, "/api/settings")
    assert code == 200, (code, settings)
    s = settings["settings"]
    if expect_clean:
        assert s.get("age_confirmed") is False, "测试实例应从未确认年龄的新库启动"
        assert s.get("dev_mode") is False
        assert s.get("model.enabled") is False
        assert s.get("screen.enabled") is False
        assert s.get("screen.cloud_consent") is False
        assert s.get("safe_caps") == {
            "max_level": 20,
            "max_command_ms": 3000,
            "min_interval_ms": 700,
            "session_cap_ms": 1200000,
            "watchdog_ms": 2000,
            "cooldown_ms": 0,
        }
        print("PASS clean defaults")

    code, payload = http_json(port, "/api/settings", {"age_confirmed": True})
    assert code == 200, (code, payload)
    print("PASS age confirm")

    ws = WSClient("127.0.0.1", port)
    seq = 0
    try:
        snap = ws.wait_type("state.snapshot")
        assert snap["payload"]["state"] == "connected", snap["payload"]
        assert snap["payload"]["device"]["connected"] is True
        assert snap["payload"]["control_owner"] is None

        # 未开始也能聊
        seq += 1
        ws.send_json(env("chat.send", {"text": "在吗"}, seq))
        first = wait_assistant(ws)
        assert first["payload"]["text"].strip()
        print("PASS chat before start")

        # 开始 AI 控制
        seq += 1
        ws.send_json(env("session.start", {"controller": "ai"}, seq))
        active = ws.wait_type("state.snapshot", lambda m: m["payload"]["state"] == "active" and m["payload"]["control_owner"] == "ai")
        assert active
        print("PASS start AI")

        # 聊天驱动 Mock 输出（占位 Brain 会下发安全意图）
        seq += 1
        ws.send_json(env("chat.send", {"text": "开始"}, seq))
        second = wait_assistant(ws)
        assert second["payload"]["text"].strip()
        wait_until(lambda: (state(port)["device"]["outputs"]["vibration"] > 0 or state(port)["device"]["outputs"]["suction"] > 0))
        print("PASS AI drives mock device:", state(port)["device"]["outputs"])

        # 切手动并下发一次手动命令
        seq += 1
        ws.send_json(env("control.set", {"owner": "manual"}, seq))
        ws.wait_type("state.snapshot", lambda m: m["payload"]["state"] == "active" and m["payload"]["control_owner"] == "manual")
        seq += 1
        ws.send_json(env("manual.command", {"kind": "vibration", "level": 10, "duration_ms": 1200}, seq))
        wait_until(lambda: state(port)["device"]["outputs"]["vibration"] == 10)
        print("PASS manual takeover")

        # 右下角停止按钮语义：停止后设备归零，但继续可以聊天
        seq += 1
        ws.send_json(env("stop.request", {"source": "button"}, seq))
        stopped = ws.wait_type("state.snapshot", lambda m: m["payload"]["state"] == "stopped")
        assert stopped["payload"]["stop"]["reason"] == "button"
        wait_until(lambda: state(port)["device"]["outputs"] == {"vibration": 0, "suction": 0})
        seq += 1
        ws.send_json(env("chat.send", {"text": "停一下"}, seq))
        after = wait_assistant(ws)
        assert after["payload"]["text"].strip()
        print("PASS stop button + continue chat")

        # Mock 断开/重连
        code, payload = http_json(port, "/api/mock", {"action": "disconnect"})
        assert code == 200, (code, payload)
        wait_until(lambda: state(port)["device"]["connected"] is False)
        code, payload = http_json(port, "/api/mock", {"action": "connect"})
        assert code == 200, (code, payload)
        wait_until(lambda: state(port)["device"]["connected"] is True)
        print("PASS mock disconnect/reconnect")

        # 干净配置下屏幕默认关闭，启动应被拒绝
        code, screen = http_json(port, "/api/screen/start", {})
        if expect_clean:
            assert code == 400, (code, screen)
            print("PASS screen disabled by default:", screen.get("error"))
        else:
            print("screen start:", code, screen.get("error") or screen.get("status"))
        http_json(port, "/api/screen/stop", {})
    finally:
        ws.close()

    print("ALL PASS", port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
