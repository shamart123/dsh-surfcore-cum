#!/usr/bin/env python3
"""春风·伴侣一键启动入口（Windows 双击「启动春风.bat」会调用它）。

只做三件事：检查环境、检查 8765 端口、启动本机网页服务并打开浏览器。
不调用托盘、不注册全局热键；停止设备仍然只使用页面右下角的红色按钮。
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def service_running(port: int) -> bool:
    """True only when this project's local API is already answering on the port."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/state", timeout=1.5) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8"))
        return isinstance(data, dict) and isinstance(data.get("snapshot"), dict) and isinstance(data.get("device"), dict)
    except (OSError, ValueError, urllib.error.URLError):
        return False


def port_in_use(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        return sock.connect_ex((HOST, port)) == 0
    finally:
        sock.close()


def share_info(port: int) -> dict:
    """Read the local-only share info; returns {} when unavailable."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/share/info", timeout=1.5) as resp:
            if resp.status != 200:
                return {}
            data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, urllib.error.URLError):
        return {}


def clean_test_settings(app) -> bool:
    """Turn off test-only switches while keeping chat history, model config and memory."""
    ok, err = app.update_settings({
        "dev_mode": False,
        "screen.enabled": False,
        "screen.cloud_consent": False,
    })
    if not ok:
        print(f"无法清理测试配置：{err}")
    return ok


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="春风·伴侣一键启动器")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"本机端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--db", default="", help="SQLite 文件路径（默认 data/chunfeng.db）")
    parser.add_argument("--device", choices=("mock", "intiface", "dk-ptpro"), default=None,
                        help="本次使用的设备后端（不填则用上次保存的选择）")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument("--share", "--tailscale", dest="share", action="store_true",
                        help="开启手机浏览器访问（只接受本机与 Tailscale 内网来源，首次需配对）")
    parser.add_argument("--clean-test-settings", action="store_true",
                        help="关闭开发管理员模式和云端画面同意等测试开关（不清聊天记录和模型配置）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if sys.version_info < (3, 11):
        print("需要 Python 3.11 或更高版本；当前是 " + sys.version.split()[0] + "。请先安装新版 Python。")
        return 2
    if not (ROOT / "chunfeng_m5" / "__main__.py").exists():
        print("找不到春风程序文件，请确认「启动春风.bat」和 chunfeng_m5 文件夹在同一个目录里。")
        return 2
    port = int(args.port)
    url = f"http://{HOST}:{port}/"

    if port != 0 and service_running(port):
        info = share_info(port) if args.share else {}
        if args.share and not info.get("enabled"):
            print("春风·伴侣已在运行，但没有开启手机访问。请先关闭正在运行的服务，再用 --share 重新启动。")
            return 3
        print("春风·伴侣已经在运行：" + url)
        if args.share:
            print("手机访问地址（仅 Tailscale 内网）：" + str(info.get("url") or ""))
            print("配对码：" + str(info.get("pair_code") or "（请在电脑端设置里查看）"))
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        print("不需要再启动第二个服务。" if args.no_browser else "已为你打开浏览器；不需要再启动第二个服务。")
        return 0
    if port != 0 and port_in_use(port):
        print(f"端口 {port} 已被其他程序占用，无法启动春风。")
        print("请关闭占用该端口的程序，或换一个端口：python start_chunfeng.py --port 8766")
        return 3

    try:
        from chunfeng_m5.app import ChunfengApp
        from chunfeng_m5.paths import default_db_path, default_share_state_path, migrate_legacy_data
        from chunfeng_m5.server import LocalServer
    except Exception as exc:  # 缺少文件或语法错误，给用户能看懂的提示
        print(f"启动失败：程序文件不完整或无法加载（{exc}）。请重新解压完整的 chunfeng-m5 压缩包。")
        return 2

    migrate_legacy_data(ROOT)
    db_path = Path(args.db).expanduser() if args.db else default_db_path()
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    app = None
    server = None
    try:
        app = ChunfengApp(
            db_path=str(db_path),
            scheduler=True,
            device_backend=args.device,
            auto_connect=False,
        )
        if args.clean_test_settings:
            if clean_test_settings(app):
                print("已关闭测试用配置（开发管理员模式、屏幕共看、云端同意）；聊天记录和模型配置未动。")
        if app.device_backend == "dk-ptpro":
            try:
                import bleak  # noqa: F401
            except Exception:
                print("提示：当前设备后端是 DK-PTPRO，但本机还没装 bleak；可到设置改用 Mock，")
                print("      或在本窗口所在环境执行：pip install bleak")
        share = bool(args.share)
        host = "0.0.0.0" if share else HOST
        tailscale_ip = None
        if share:
            from chunfeng_m5.share import tailscale_ipv4
            tailscale_ip = tailscale_ipv4()
            if not tailscale_ip:
                print("提示：没有检测到 Tailscale IPv4。请确认 Tailscale 已登录；")
                print("      即使没有检测到，本服务也只接受 Tailscale 内网来源，不会对校园网开放。")
        server = LocalServer(
            app,
            host=host,
            port=port,
            share=share,
            share_state_path=default_share_state_path(),
            public_url=(f"http://{tailscale_ip}:{port}/" if tailscale_ip else None),
        ).start()
        print("")
        print("春风·伴侣已启动：" + server.url)
        if share:
            access = getattr(getattr(server, "httpd", None), "access", None)
            print("手机访问地址（仅 Tailscale 内网）：" + server.share_url)
            if access is not None:
                print("配对码：" + access.pair_code + "（只在电脑端显示；手机首次输入一次）")
            print("提示：手机和电脑需登录同一个 Tailscale 网络；校园网其他设备无法访问。")
        print("数据库：" + str(db_path))
        print("设备后端：" + str(app.device_backend))
        print("")
        print("使用说明：")
        print("  · 浏览器会自动打开；没有打开就把上面的地址复制到浏览器。")
        print("  · 第一次进入要先确认已满 18 周岁。")
        print("  · 停止设备只使用页面右下角的红色按钮；关闭页面不会停止设备。")
        print("  · 关闭这个窗口或按 Ctrl+C 会退出服务（退出前会把设备归零）。")
        print("")
        settings = app.store.all_settings()
        test_flags = []
        if settings.get("dev_mode") is True:
            test_flags.append("开发管理员模式（不写长期记忆）")
        if settings.get("screen.cloud_consent") is True:
            test_flags.append("屏幕云端同意")
        if test_flags and not args.clean_test_settings:
            print("注意：这台电脑的数据库里保存了测试配置：" + "、".join(test_flags) + "。")
            print("      正式使用前可在页面「设置」中关闭，或下次启动执行 python start_chunfeng.py --clean-test-settings。")
            print("")
        if not args.no_browser:
            try:
                webbrowser.open(server.url)
            except Exception:
                pass
        while not app.exit_requested():
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        print(f"启动失败：无法监听端口 {port} 或打开数据库（{exc}）。")
        print("请检查端口是否被占用、数据库文件是否被其他程序锁定。")
        return 3
    except Exception as exc:
        print(f"启动失败：{type(exc).__name__}: {exc}")
        print("请把这段提示和窗口里的完整内容发给维护者。")
        return 1
    finally:
        if server is not None:
            try:
                server.stop()
            except Exception:
                pass
        if app is not None:
            try:
                app.shutdown()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
