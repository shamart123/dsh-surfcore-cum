"""真机联调前探测：Intiface 端口 + DK-PTPRO 蓝牙广播 + 本机环境。

只做被动探测，不连接设备、不发送任何控制指令。

用法：
    python tools/device_probe.py
    python tools/device_probe.py --timeout 10 --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import socket
import sys
from typing import Any

DK_SERVICE = "0000ffac-0000-1000-8000-00805f9b34fb"
DK_NAMES = {"dk-ptpro", "tf-ptpro"}


def probe_intiface(host: str = "127.0.0.1", port: int = 12345, timeout: float = 1.0) -> dict[str, Any]:
    """检查 Intiface Central 的本地 WebSocket 端口是否在监听。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"reachable": True, "host": host, "port": port}
    except OSError as exc:
        return {
            "reachable": False,
            "host": host,
            "port": port,
            "reason": f"{type(exc).__name__}: {exc}",
        }


async def scan_ble(timeout: float) -> dict[str, Any]:
    """扫描附近 BLE 广播，按 DK-PTPRO 名称或目标服务 UUID 匹配。"""
    try:
        from bleak import BleakScanner
    except ImportError:
        return {
            "bluetooth_available": False,
            "reason": "缺少 bleak，请先执行 pip install bleak",
            "seen_count": 0,
            "matches": [],
        }

    try:
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    except Exception as exc:  # noqa: BLE001 - 探测工具需要把蓝牙错误如实报给用户
        return {
            "bluetooth_available": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "seen_count": 0,
            "matches": [],
        }

    matches: list[dict[str, Any]] = []
    for address, (device, adv) in found.items():
        name = str(device.name or getattr(adv, "local_name", "") or "").strip()
        uuids = [str(u).lower() for u in (getattr(adv, "service_uuids", None) or [])]
        if name.casefold() in DK_NAMES or DK_SERVICE in uuids:
            matches.append({"address": address, "name": name, "service_uuids": uuids})
    return {
        "bluetooth_available": True,
        "seen_count": len(found),
        "matches": matches,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass

    parser = argparse.ArgumentParser(description="春风 M6 真机联调探测（只读）")
    parser.add_argument("--timeout", type=float, default=8.0, help="BLE 扫描秒数（默认 8）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    intiface = probe_intiface()
    ble = asyncio.run(scan_ble(max(1.0, args.timeout)))
    result = {
        "intiface": intiface,
        "ble": ble,
        "runtime": {"python": sys.version.split()[0], "platform": sys.platform},
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("Intiface Central (127.0.0.1:12345):", "可达" if intiface["reachable"] else f"不可达（{intiface.get('reason', '')}）")
        if ble["bluetooth_available"]:
            if ble["matches"]:
                print("发现目标设备：")
                for item in ble["matches"]:
                    print(f"  - {item['address']} {item['name'] or '(无名称)'} uuids={item['service_uuids']}")
            else:
                print(f"蓝牙扫描完成：附近 {ble['seen_count']} 个广播设备，未发现 DK-PTPRO / TF-PTPRO 或服务 {DK_SERVICE}。")
        else:
            print(f"蓝牙扫描失败：{ble.get('reason', '')}")

    ok = bool(intiface["reachable"] or ble.get("matches"))
    if not ok:
        print("结论：当前没有可用于真机联调的入口。请开启 DK-PTPRO 广播（建议靠近电脑并确认未被手机占用），或启动 Intiface Central 并连接设备。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
