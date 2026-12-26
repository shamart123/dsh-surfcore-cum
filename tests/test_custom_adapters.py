"""自定义适配器发现/加载/创建，以及脱敏诊断接口的单测（不依赖真机）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from chunfeng_device.adapters import (
    DeviceAdapter,
    available_backends,
    create_adapter,
    discover_custom_backends,
)
from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.diagnostics import diagnostic_mask, diagnostic_text, diagnostic_value

_VALID = """\
from chunfeng_device.adapters import DeviceAdapter

BACKEND = "my-device"
LABEL = "我的设备"


class MyDeviceAdapter(DeviceAdapter):
    backend = "my-device"

    def scan(self):
        return []

    def connect(self, device_id: str):
        return {"id": device_id, "name": "My", "kinds": ["vibration"], "backend": "my-device"}

    def disconnect(self):
        self.stop_all()

    def apply(self, kind, level, duration_ms):
        return None

    def zero(self, kind):
        return None

    def get_outputs(self):
        return {}

    def stop_all(self):
        return None


def create():
    return MyDeviceAdapter()
"""

_BAD_BACKEND = """\
from chunfeng_device.adapters import DeviceAdapter

BACKEND = "Bad_Name!"


class X(DeviceAdapter):
    backend = "Bad_Name!"


def create():
    return X()
"""


class CustomAdapterTests(unittest.TestCase):
    def _with_dir(self, files: dict[str, str]) -> tuple[str, str]:
        tmp = tempfile.mkdtemp(prefix="cf-adapters-")
        for name, text in files.items():
            Path(tmp, name).write_text(text, encoding="utf-8")
        return tmp, tmp

    def test_discover_and_create_valid_adapter(self) -> None:
        tmp, _ = self._with_dir({"my_device.py": _VALID})
        with mock.patch.dict(os.environ, {"CHUNFENG_ADAPTER_DIR": tmp}):
            backends = available_backends()
            self.assertIn("my-device", backends)
            self.assertIn("mock", backends)
            self.assertIn("dk-ptpro", backends)
            adapter = create_adapter("my-device")
            self.assertIsInstance(adapter, DeviceAdapter)
            self.assertEqual(adapter.backend, "my-device")
            self.assertEqual(adapter.connect("x")["backend"], "my-device")

    def test_invalid_backend_name_is_skipped(self) -> None:
        tmp, _ = self._with_dir({"bad_name.py": _BAD_BACKEND})
        with mock.patch.dict(os.environ, {"CHUNFENG_ADAPTER_DIR": tmp}):
            self.assertNotIn("bad_name", discover_custom_backends())

    def test_underscore_files_are_skipped(self) -> None:
        tmp, _ = self._with_dir({"_hidden.py": _VALID})
        with mock.patch.dict(os.environ, {"CHUNFENG_ADAPTER_DIR": tmp}):
            self.assertEqual(discover_custom_backends(), {})

    def test_create_unknown_backend_raises(self) -> None:
        with mock.patch.dict(os.environ, {"CHUNFENG_ADAPTER_DIR": tempfile.mkdtemp()}):
            with self.assertRaises(ValueError):
                create_adapter("no-such-backend")


class DiagnosticsTests(unittest.TestCase):
    def make_app(self, **kwargs) -> ChunfengApp:
        os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")
        return ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            device_backend="mock",
            **kwargs,
        )

    def test_diagnostics_payload_is_sanitized_and_complete(self) -> None:
        app = self.make_app()
        try:
            payload = app.device_diagnostics_payload()
            self.assertIn("schema", payload)
            self.assertEqual(payload["backend"], "mock")
            self.assertIn("mock", payload["available_backends"])
            self.assertIn("redaction_note", payload)
            self.assertIn("connection", payload)
            self.assertIn("scan", payload)
            self.assertIn("adapter_diagnostics", payload)
        finally:
            app.shutdown()

    def test_diagnostic_text_redacts_profile_paths_and_mac(self) -> None:
        redacted = diagnostic_text(
            "C:\\" + "Users" + "\\Alice\\AppData\\Local\\Chunfeng 设备 23:DE:B9:B6:C6:2C 已断开"
        )
        self.assertNotIn("Alice", redacted)
        self.assertNotIn("23:DE", redacted)
        self.assertIn("<USER>", redacted)
        self.assertIn("<BT-ADDR>", redacted)

    def test_diagnostic_values_redact_long_numbers_and_mac_identifiers(self) -> None:
        self.assertEqual(diagnostic_value(42), 42)
        long_id = int("123" + "456789")
        self.assertEqual(diagnostic_value(long_id), "<NUM>")
        self.assertEqual(diagnostic_value(long_id + 0.5), "<NUM>")
        self.assertEqual(diagnostic_mask("23:DE:B9:B6:C6:2C"), "<BT-ADDR>")
        self.assertEqual(diagnostic_mask("AB12345678"), "***5678")


if __name__ == "__main__":
    unittest.main()
