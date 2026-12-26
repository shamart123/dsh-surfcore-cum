"""无真机回放工具：用录制好的协议步骤驱动设备守护（Mock 或自定义适配器）。

输入是一个 JSON 文件，字段：
  {"backend": "mock", "steps": [{"ms": 0, "type": "hello", "payload": {}}, ...]}

- `ms` 是相对上一步的偏移；守护用它推进安全状态机（心跳租约、命令到期、看门狗）。
- `type`/`payload` 与 `chunfeng_device` 的 stdio 协议一致（见 `chunfeng_device/protocol.py`）。
- 支持 `heartbeat`（续租）、`arm`（心跳后立即 arm）、`set`、`stop_all`、`shutdown` 等，
  因此可以无真机复现"到点归零 / 看门狗 / 心跳续租"等时序。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chunfeng_device.daemon import DeviceDaemon  # noqa: E402
from chunfeng_device.protocol import make_envelope  # noqa: E402
from chunfeng_device.safety import Limits  # noqa: E402


class ReplayClock:
    def __init__(self) -> None:
        self._now = 0

    def now_ms(self) -> int:
        return self._now

    def advance(self, delta_ms: int) -> None:
        self._now += max(0, int(delta_ms))


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise SystemExit(f"{path.name}：必须是 'backend' 与 'steps' 结构")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回放设备协议步骤（无需真机）")
    parser.add_argument("path", help="步骤 JSON 文件路径")
    parser.add_argument("--backend", default=None, help="覆盖 JSON 里的 backend")
    parser.add_argument("--max-level", type=int, default=100)
    parser.add_argument("--max-command-ms", type=int, default=60000)
    parser.add_argument("--min-interval-ms", type=int, default=0)
    parser.add_argument("--watchdog-ms", type=int, default=60000)
    args = parser.parse_args(argv)

    data = load(Path(args.path))
    backend = args.backend or data.get("backend") or "mock"
    clock = ReplayClock()
    daemon = DeviceDaemon(
        backend=backend,
        clock=clock,
        limits=Limits(
            max_level=args.max_level,
            max_command_ms=args.max_command_ms,
            min_interval_ms=args.min_interval_ms,
        ),
        watchdog_ms=args.watchdog_ms,
    )

    counter = 0
    for step in data["steps"]:
        if not isinstance(step, dict):
            raise SystemExit("每个 step 必须是对象")
        clock.advance(int(step.get("ms") or 0))
        counter += 1
        envelope = make_envelope(
            str(step.get("type") or ""),
            dict(step.get("payload") or {}),
            f"replay-{counter:06d}",
            clock.now_ms(),
        )
        responses = daemon.handle(envelope)
        if responses:
            print(f"@{clock.now_ms():>6}ms  {envelope['type']:<10}", flush=True)
            for response in responses:
                print("    " + json.dumps(response, ensure_ascii=False, separators=(",", ":")), flush=True)
        if not daemon.running:
            break

    daemon.emergency_close()
    print("replay finished", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
