"""M3 本机入口：起 HTTP/WS 服务、打开界面、注册托盘与全局热键。"""
from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from .app import ChunfengApp
from .desktop import DesktopShell
from .paths import default_db_path, default_share_state_path, migrate_legacy_data, user_data_dir
from .server import LocalServer

BASE_DIR = Path(__file__).resolve().parents[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="chunfeng_m5", description="春风·伴侣 M5 本机服务、界面、设备接入与人格记忆")
    parser.add_argument("--port", type=int, default=8765, help="端口，0 表示自动选空闲端口（默认 8765）")
    parser.add_argument("--db", default="", help="SQLite 文件路径（默认每用户数据目录）")
    parser.add_argument("--no-mock", action="store_true", help="不使用内置 Mock 设备（真机适配器从 M4 开始）")
    parser.add_argument("--device", choices=("mock", "intiface", "dk-ptpro"), default=None, help="设备后端；不填则用上次保存的选择（默认 mock）")
    parser.add_argument("--no-tray", action="store_true", help="不创建托盘图标")
    parser.add_argument("--no-hotkey", action="store_true", help="兼容旧参数；热键已停用，停止只用页面按钮")
    parser.add_argument("--hotkey", default="", help="兼容旧参数；热键已停用")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument(
        "--share", "--tailscale", dest="share", action="store_true",
        help="开启手机浏览器访问（只接受本机与 Tailscale 内网来源，首次需配对）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    migrate_legacy_data(BASE_DIR)
    db_path = Path(args.db).expanduser() if args.db else default_db_path()
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    app = ChunfengApp(
        db_path=str(db_path),
        mock=not args.no_mock,
        scheduler=True,
        device_backend=args.device,
        auto_connect=False,
    )
    host = "0.0.0.0" if args.share else "127.0.0.1"
    server = LocalServer(
        app,
        host=host,
        port=args.port,
        share=args.share,
        share_state_path=default_share_state_path(),
    ).start()
    quit_event = threading.Event()
    shell: DesktopShell | None = None
    if not args.no_tray:
        shell = DesktopShell(
            app,
            server.url,
            enable_tray=not args.no_tray,
            enable_hotkey=False,
            on_quit=quit_event.set,
        )
        started = shell.start()
        if not started:
            app.hotkey_status = shell.status
    else:
        app.hotkey_status = "托盘已禁用；停止只用页面按钮"

    print(f"春风·伴侣 M5 已启动：{server.url}")
    if args.share:
        access = getattr(getattr(server, "httpd", None), "access", None)
        print(f"手机访问地址（仅 Tailscale 内网）：{server.share_url}")
        if access is not None:
            print(f"配对码：{access.pair_code}（只在电脑端显示；手机首次输入一次）")
        print("提示：手机和电脑需登录同一个 Tailscale 网络；校园网其他设备无法访问。")
    print(f"设备后端：{app.device_backend}")
    print(f"托盘/热键：{app.hotkey_status}")
    print(f"数据库：{db_path}")
    print("按 Ctrl+C 或托盘菜单“退出”结束。")
    if not args.no_browser:
        try:
            webbrowser.open(server.url)
        except Exception:
            pass
    try:
        while not quit_event.is_set() and not app.exit_requested():
            quit_event.wait(0.4)
            pass
    except KeyboardInterrupt:
        pass
    finally:
        if shell is not None:
            shell.stop()
        server.stop()
        app.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
