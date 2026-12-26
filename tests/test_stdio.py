import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from chunfeng_device import __main__ as entry
from chunfeng_device.adapters import MockAdapter


ROOT = Path(__file__).resolve().parents[1]


def envelope(type_, payload=None, msg_id="c1"):
    return {
        "v": 1,
        "type": type_,
        "id": msg_id,
        "ts": 0,
        "payload": payload or {},
    }


class FailStdout:
    def __init__(self, exc):
        self.exc = exc

    def write(self, text):
        raise self.exc

    def flush(self):
        raise self.exc


class TestStdio(unittest.TestCase):
    def test_line_protocol_round_trip_utf8(self):
        lines = [
            "not json",
            json.dumps(envelope("hello", msg_id="c1"), ensure_ascii=False),
            json.dumps(envelope("connect", {"device_id": "不存在的设备"}, "c2"), ensure_ascii=False),
            json.dumps(envelope("scan", msg_id="c3"), ensure_ascii=False),
            json.dumps(envelope("connect", {"device_id": "mock-1"}, "c4"), ensure_ascii=False),
            json.dumps(envelope("heartbeat", msg_id="c5"), ensure_ascii=False),
            json.dumps(envelope("arm", msg_id="c6"), ensure_ascii=False),
            json.dumps(
                envelope("set", {"kind": "vibration", "level": 10, "duration_ms": 1000}, "c7"),
                ensure_ascii=False,
            ),
            json.dumps(envelope("stop_all", {"reason": "button"}, "c8"), ensure_ascii=False),
            json.dumps(envelope("shutdown", msg_id="c9"), ensure_ascii=False),
        ]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "chunfeng_device", "--backend", "mock", "--watchdog-ms", "5000"],
            input="\n".join(lines) + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(ROOT),
            env=env,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        types = [m["type"] for m in out]
        self.assertEqual(types[0], "error")
        self.assertEqual(types[1], "ready")
        self.assertEqual(types[2], "error")
        self.assertIn("device.list", types)
        self.assertIn("command.result", types)
        self.assertIn("stopped", types)
        self.assertEqual(types[-2:], ["stopped", "device.state"])
        bad_device = out[2]
        self.assertEqual(bad_device["payload"]["code"], "invalid_command")
        self.assertIn("不存在的设备", bad_device["payload"]["message"])
        applied = next(m for m in out if m["type"] == "command.result")
        self.assertEqual(
            applied["payload"]["applied"],
            {"kind": "vibration", "level": 10, "duration_ms": 1000},
        )
        stopped = next(m for m in out if m["type"] == "stopped")
        self.assertEqual(stopped["payload"]["reason"], "button")

    def test_eof_zeroes_and_closes(self):
        adapter = MockAdapter()
        with (
            patch("chunfeng_device.daemon.create_adapter", return_value=adapter),
            patch.object(sys, "stdin", io.StringIO("")),
            patch.object(sys, "stdout", io.StringIO()),
        ):
            rc = entry.main(["--backend", "mock", "--watchdog-ms", "5000"])
        self.assertEqual(rc, 0)
        self.assertIn(("stop_all",), adapter.calls)
        self.assertIn(("close",), adapter.calls)

    def test_broken_stdout_zeroes_and_closes(self):
        adapter = MockAdapter()
        stdin = io.StringIO(json.dumps(envelope("hello")) + "\n")
        with (
            patch("chunfeng_device.daemon.create_adapter", return_value=adapter),
            patch.object(sys, "stdin", stdin),
            patch.object(sys, "stdout", FailStdout(BrokenPipeError("closed"))),
        ):
            rc = entry.main(["--backend", "mock", "--watchdog-ms", "5000"])
        self.assertEqual(rc, 0)
        self.assertIn(("stop_all",), adapter.calls)
        self.assertIn(("close",), adapter.calls)

    def test_unexpected_exception_still_zeroes_and_closes(self):
        adapter = MockAdapter()
        stdin = io.StringIO(json.dumps(envelope("hello")) + "\n")
        with (
            patch("chunfeng_device.daemon.create_adapter", return_value=adapter),
            patch.object(sys, "stdin", stdin),
            patch.object(sys, "stdout", FailStdout(RuntimeError("boom"))),
        ):
            with self.assertRaises(RuntimeError):
                entry.main(["--backend", "mock", "--watchdog-ms", "5000"])
        self.assertIn(("stop_all",), adapter.calls)
        self.assertIn(("close",), adapter.calls)


if __name__ == "__main__":
    unittest.main()
