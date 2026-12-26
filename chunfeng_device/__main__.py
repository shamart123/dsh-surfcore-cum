"""stdio 入口：一行一条 JSON 信封，心跳/看门狗与到期由逻辑时钟驱动。"""

from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
from typing import Any

from .adapters import available_backends
from .daemon import DeviceDaemon
from .safety import Limits


class MonotonicClock:
    def __init__(self) -> None:
        self._base = time.monotonic_ns()

    def now_ms(self) -> int:
        return (time.monotonic_ns() - self._base) // 1_000_000


def _configure_stdio() -> None:
    """协议要求 UTF-8 且 LF 行尾；Windows 管道默认是 locale 编码。"""
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8", errors="strict")
        except (AttributeError, ValueError, OSError):
            pass
    try:
        sys.stdout.reconfigure(newline="\n")
    except (AttributeError, ValueError, OSError):
        pass


def _write(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _read_stdin(q: "queue.Queue[str | None]", stream: Any) -> None:
    try:
        for line in stream:
            q.put(line)
    finally:
        q.put(None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="春风 M1 设备守护（stdio JSON Lines）")
    parser.add_argument("--backend", default="mock")
    parser.add_argument("--watchdog-ms", type=int, default=2000)
    parser.add_argument("--max-level", type=int, default=20)
    parser.add_argument("--max-command-ms", type=int, default=3000)
    parser.add_argument("--min-interval-ms", type=int, default=700)
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.backend not in available_backends():
        parser.error(f"未知设备后端：{args.backend}（可用：{', '.join(sorted(available_backends()))}）")
    clock = MonotonicClock()
    daemon = DeviceDaemon(
        backend=args.backend,
        clock=clock,
        limits=Limits(
            max_level=args.max_level,
            max_command_ms=args.max_command_ms,
            min_interval_ms=args.min_interval_ms,
        ),
        watchdog_ms=args.watchdog_ms,
    )
    inbox: "queue.Queue[str | None]" = queue.Queue()
    reader = threading.Thread(target=_read_stdin, args=(inbox, sys.stdin), daemon=True)
    reader.start()
    sentinel = object()

    try:
        while daemon.running:
            deadline = daemon.next_deadline_ms()
            timeout: float | None
            if deadline is None:
                # 适配器心跳线程可能异步标记失联；无截止时间时也要定期 tick 检查。
                timeout = 0.2
            else:
                timeout = min(0.2, max(0.0, (deadline - clock.now_ms()) / 1000.0))
            try:
                item = inbox.get(timeout=timeout)
            except queue.Empty:
                item = sentinel

            # 安全优先：任何消息处理前先用当前时钟推进到期/看门狗。
            # 即使队列里恰好有一个迟到的心跳/命令，也必须先 tick 再处理它。
            for message in daemon.tick():
                _write(message)

            if item is sentinel:
                continue
            if item is None:
                break
            line = str(item).strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                _write(daemon.error_response("invalid_command", f"malformed JSON: {exc.msg}"))
                continue
            for message in daemon.handle(obj):
                _write(message)
    except (BrokenPipeError, OSError):
        # stdout 断开：不能再写状态，但必须走 finally 归零。
        pass
    except KeyboardInterrupt:
        return 130
    finally:
        daemon.emergency_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
