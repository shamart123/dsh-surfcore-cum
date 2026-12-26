"""临时端到端探针：Spring 的 SurfCore 主脑路径（真实 host.json / pet-api）。"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

M5 = Path(__file__).resolve().parents[1]
ROOT = M5.parent
sys.path.insert(0, str(M5))
sys.path.append(str(M5 / "chunfeng-core"))

from chunfeng_m5.app import ChunfengApp  # noqa: E402


def main() -> None:
    fixed = 1_800_000_000_000
    tmp = tempfile.mkdtemp(prefix="m5-bridge-probe-")
    db = str(Path(tmp) / "probe.db")
    app = ChunfengApp(db, scheduler=False, mock=True, now_ms=fixed, clock=lambda: fixed)
    try:
        ok, msg = app.update_settings(
            {"age_confirmed": True, "brain.provider": "surfcore", "model.enabled": False}
        )
        before = app.machine.state
        provider = app.brain.describe()
        before_count = len(app.history(200))
        ok_sim, sim_msg = app.simulate_event("connect")
        deadline = time.time() + 45
        assistant = None
        while time.time() < deadline:
            hist = app.history(200)
            for m in hist[before_count:]:
                if m.get("role") == "assistant":
                    assistant = m
                    break
            if assistant is not None:
                break
            time.sleep(0.25)
        out = {
            "settings": {"ok": ok, "msg": msg},
            "state": app.machine.state,
            "state_before": before,
            "provider": provider,
            "sim": {"ok": ok_sim, "msg": sim_msg},
            "assistant": assistant,
            "session_history": app.history(20),
            "sim_connect_count": getattr(app, "_sim_connect_count", None),
            "context": app.settings_payload().get("context"),
            "surfcore_status": app.surfcore_client.status(fresh=True),
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        app.shutdown()


if __name__ == "__main__":
    main()
