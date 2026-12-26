"""对正在运行的 M3 服务做一次真实 WebSocket 冒烟（连接测试里的 WSClient，不依赖额外库）。

用法：先启动 `python -m chunfeng_m5 --no-tray --no-hotkey --no-browser`，
再运行 `python tools/smoke_live.py [端口]`。
"""
import sys
import time
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_server import WSClient  # noqa: E402


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/settings",
        data=json.dumps({"age_confirmed": True}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{port}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=4) as resp:
        resp.read()
    ws = WSClient("127.0.0.1", port)
    try:
        now = int(time.time() * 1000)
        snap = ws.wait_type("state.snapshot")
        print("initial:", snap["payload"]["state"])
        ws.send_json({"v": 1, "type": "session.start", "id": "l1", "ts": now, "payload": {"controller": "ai"}})
        active = ws.wait_type("state.snapshot", lambda m: m["payload"]["state"] == "active")
        print("start:", active["payload"]["state"], active["payload"]["control_owner"])
        ws.send_json({"v": 1, "type": "chat.send", "id": "l2", "ts": now, "payload": {"text": "开始"}})
        for _ in range(12):
            msg = ws.recv_json(3)
            if msg.get("type") == "message" and msg["payload"]["role"] == "assistant":
                print("assistant:", msg["payload"]["text"][:24])
                break
        ws.send_json({"v": 1, "type": "stop.request", "id": "l3", "ts": now, "payload": {"source": "button"}})
        stopped = ws.wait_type("state.snapshot", lambda m: m["payload"]["state"] == "stopped")
        print("stop:", stopped["payload"]["state"], stopped["payload"]["stop"]["reason"])
    finally:
        ws.close()


if __name__ == "__main__":
    main()
