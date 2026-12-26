"""Build the clean external review package r5."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "chunfeng-m5"
TOP = "chunfeng-clean-review-2026-12-25-r5"
OUT = ROOT / f"{TOP}.zip"

SOURCE_FILES = [
    "CHANGELOG.md", "FIRST-RUN-CHECKLIST.md", "LICENSE", "PRIVACY.md", "README.md",
    "THIRD-PARTY-NOTICES.md", "requirements.txt", "start_chunfeng.py",
    "启动春风.bat", "安装桌面快捷方式.bat",
]
SOURCE_DIRS = ["chunfeng_core", "chunfeng_device", "chunfeng_m5", "contracts", "core_tests", "tests", "tools"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".log", ".db", ".db-wal", ".db-shm", ".zip", ".exe"}
TOOLS_ALLOW = {
    "accept_dsh_plugin.py", "build_dsh_plugin.py", "build_public_release.py",
    "create_desktop_shortcut.ps1", "install_surfcore_carrier.py",
    "package_hygiene.py", "PUBLIC-RELEASE-README.md",
}
PLUGIN_FILES = [
    "ACCEPTANCE-2026-12-25.md", "DETAIL.md", "LICENSE", "PRIVACY.md", "README.md",
    "THIRD-PARTY-NOTICES.md", "client.js", "cordis.patch.yml", "index.js", "package.json",
    "CHANGELOG.md", "FIRST-RUN-CHECKLIST.md",
]


def wanted(rel: Path) -> bool:
    if any(part in SKIP_PARTS for part in rel.parts):
        return False
    if rel.suffix.lower() in SKIP_SUFFIXES:
        return False
    if rel.parts and rel.parts[0] == "tools" and len(rel.parts) == 2:
        return rel.name in TOOLS_ALLOW
    if rel.parts and rel.parts[0] == "chunfeng_m5" and "web" in rel.parts:
        if any(x in rel.parts for x in ("voices", "lab")):
            return False
    return True


def main() -> int:
    files: dict[str, bytes] = {}

    def add(path: Path, arc: str) -> None:
        files[arc] = path.read_bytes()

    add(ROOT / "chunfeng-public-release-draft.zip", "releases/chunfeng-public-release-draft.zip")
    add(PROJECT / "dist" / "dsh-chunfeng-0.1.0.zip", "releases/dsh-chunfeng-0.1.0.zip")

    for name in SOURCE_FILES:
        p = PROJECT / name
        if p.exists():
            add(p, f"source/chunfeng-m5/{name}")
    for d in SOURCE_DIRS:
        base = PROJECT / d
        for p in sorted(base.rglob("*")):
            if p.is_file():
                rel = p.relative_to(PROJECT)
                if wanted(rel):
                    add(p, f"source/chunfeng-m5/{rel.as_posix()}")

    old = ROOT / "chunfeng-clean-review-2026-12-25-r4.zip"
    with zipfile.ZipFile(old) as z:
        for name in ("ACCEPTANCE-2026-12-25.md", "DETAIL.md"):
            files[f"plugin-source/{name}"] = z.read(f"chunfeng-clean-review-2026-12-25-r4/plugin-source/{name}")
    for name in PLUGIN_FILES:
        p = ROOT / "dsh-chunfeng" / name
        if p.exists():
            add(p, f"plugin-source/{name}")

    readme = """# 春风·伴侣 — 对外干净审查包（r5）

生成日期：2026-12-25（在 AI 控制灵敏度功能加入后更新）
用途：供第三方审查与干净环境复核。本包不含数据库、聊天记录、API Key/令牌、日志、截图或实验素材；保留构建时卫生检查门禁。

## 包内结构
- `releases/chunfeng-public-release-draft.zip`：对外发布草稿（源码、SurfCore 补丁与回滚安装脚本、Windows x64 便携 Python 3.12.10 + bleak、许可证/隐私/第三方声明、首次使用检查清单、CHANGELOG）。
- `releases/dsh-chunfeng-0.1.0.zip`：DSH 本地插件分发包（自带便携运行时、应用代码、插件入口与文档，不含 `voices/`、`lab/` 音频）。
- `source/chunfeng-m5/`：与发布版本一致的干净源码快照（服务、网页前端、设备层、契约、测试、构建脚本；不含运行时和任何用户数据）。
- `plugin-source/`：DSH 插件 Host/Client 入口、包配置、README、验收与细节文档。
- `README-对外审查说明.md`；`SHA256SUMS.txt`。

## r5 相对 r4 的增量
- 新增「AI 控制灵敏度」：设置 →「AI 控制灵敏度」滑块 50%–200%，默认 100%；只缩放 AI 对话 `device_intents` 档位，换算结果继续受当前强度上限和协议范围截断；手动控制、停止、失联/看门狗和视频节奏不受影响。
- 服务端设置校验（仅 50–200 整数、原子回滚）、模型提示词、状态快照与本机 SQLite 设置均已接入；新增后端测试并更新 README、首次使用清单、更新记录。
- Spring 全量 215 项测试通过，`node tests/web_smoke.mjs` 通过，发布 ZIP 卫生扫描通过；8765 在线服务已更新并验证设置默认值。

## 当前已知边界（审查重点）
1. 尚未代码签名，也无零代码签名安装器；Windows 可能提示未知发布者/SmartScreen，本包不声称已解决。
2. 便携运行时仅 Windows x64；DSH 插件要求 DSH ^0.3.0-rc.5；SurfCore 补丁链只在修改版 0.8.9 验证过。
3. DSH 插件与旧 SurfCore `chunfeng-web` 扩展不要同时启用；两者都会托管 8765。
4. 许可证：原创代码 MIT；SurfCore 适配文件按上游 MIT 附带原文；默认立绘 `deepseek-maid.jpg` 为 CC BY-NC-SA 4.0（非商业，商用须替换并取得授权）；音效素材未随包分发。
5. 安全模型：停止只由页面右下角红色按钮触发，设备失联/看门狗自动归零；默认强度 20、单条 3000ms、最小间隔 700ms、看门狗 2000ms；不内置语义内容审核。
6. 手机访问默认关闭；开启后仅本机/Tailscale 来源，需配对码，令牌 HttpOnly Cookie，可重置。
7. 设备兼容：目前仅验证 Mock 与 DK-PTPRO；不保证兼容其他情趣设备，其他型号需自行研究适配。
"""
    readme_name = "README-对外审查说明.md"
    files[readme_name] = readme.encode("utf-8")

    sums = []
    for rel in sorted(files):
        digest = hashlib.sha256(files[rel]).hexdigest()
        sums.append(f"{digest}  {rel}")
    files["SHA256SUMS.txt"] = ("\n".join(sums) + "\n").encode("utf-8")

    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel in sorted(files):
            z.writestr(f"{TOP}/{rel}", files[rel])
    print(f"wrote {OUT} entries={len(files)} bytes={OUT.stat().st_size}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
