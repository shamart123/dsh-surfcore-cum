"""Build the final clean external review package (r8)."""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "chunfeng-m5"
TOP = "chunfeng-clean-review-2026-12-26-r8"
OUT = ROOT / f"{TOP}.zip"

SOURCE_FILES = [
    "ADAPTER-GUIDE.md", "CHANGELOG.md", "FIRST-RUN-CHECKLIST.md", "LICENSE",
    "PRIVACY.md", "README.md", "THIRD-PARTY-NOTICES.md", "requirements.txt",
    "requirements-lock.txt", "start_chunfeng.py", "启动春风.bat",
    "安装桌面快捷方式.bat",
]
SOURCE_DIRS = [
    ".github", "chunfeng_core", "chunfeng_device", "chunfeng_m5", "contracts",
    "core_tests", "custom_adapters", "docs", "plugin-src", "tests", "tools",
]
SKIP_PARTS = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".git", "node_modules",
    "screenshots", "voices", "lab", "runtime", "upstream-backup",
    "data", "data-backup-acceptance-20261225", "backups", "install-backups",
    "logs", "dist", "tts-lab",
}
SKIP_SUFFIXES = {
    ".pyc", ".pyo", ".log", ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3",
    ".zip", ".exe", ".wav", ".mp3", ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".ico", ".whl", ".ttf", ".woff", ".woff2", ".pdf",
}
PLUGIN_FILES = [
    "CHANGELOG.md", "FIRST-RUN-CHECKLIST.md", "LICENSE", "PRIVACY.md", "README.md",
    "THIRD-PARTY-NOTICES.md", "ADAPTER-GUIDE.md", "client.js", "cordis.patch.yml",
    "icon.svg", "index.js", "package.json",
]


def wanted(rel: Path) -> bool:
    if any(part in SKIP_PARTS for part in rel.parts):
        return False
    if rel.suffix.lower() in SKIP_SUFFIXES:
        return False
    if rel.parts and rel.parts[0] == "tools" and len(rel.parts) == 2:
        return rel.suffix.lower() in {".py", ".ps1", ".md"}
    if rel.parts and rel.parts[0] == "docs" and rel.suffix.lower() != ".md":
        return False
    return True


def add_tree(files: dict[str, bytes], base: Path, prefix: str) -> None:
    if not base.exists():
        return
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(base)
        if wanted(rel):
            files[f"{prefix}/{rel.as_posix()}"] = p.read_bytes()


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
        add_tree(files, PROJECT / d, f"source/chunfeng-m5/{d}")

    for name in PLUGIN_FILES:
        p = PROJECT / "plugin-src" / name
        if p.exists():
            add(p, f"plugin-source/{name}")
    add_tree(files, PROJECT / "plugin-src" / "locale", "plugin-source/locale")
    add_tree(files, PROJECT / "plugin-src" / "docs", "plugin-source/docs")

    add_tree(
        files,
        PROJECT / "surfcore-extension" / "surfcore-chunfeng-carrier",
        "surfcore-source",
    )

    readme = """# 春风·伴侣 — 最终对外干净审查包（r8）

生成日期：2026-12-26
用途：最后一次代码审查与干净环境复核。不含数据库、聊天记录、API Key/令牌、日志、截图、音效素材或本地备份。

## 包内结构
- `releases/chunfeng-public-release-draft.zip`：对外发布草稿（Spring 服务/网页/设备层、SurfCore 补丁与回滚安装脚本、Windows x64 便携 Python 3.12.10 + bleak、许可证/隐私/第三方声明、首次使用检查清单、CHANGELOG）。
- `releases/dsh-chunfeng-0.1.0.zip`：DSH 本地插件分发包（自带便携运行时、应用代码、插件入口与文档，不含 voices/lab 音频）。
- `source/chunfeng-m5/`：干净源码快照（核心/设备/服务/网页前端/契约/测试/核心测试/构建工具/文档/custom_adapters/CI 工作流）。
- `plugin-source/`：DSH 插件 Host/Client 入口、包配置、locale、README 与验收/细节文档（不含 app 代码副本与 runtime，避免重复）。
- `surfcore-source/`：SurfCore 第三载体适配文件与 chunfeng-web 扩展源码（不含 runtime 与 upstream-backup）。
- `README-对外审查说明.md`；`SHA256SUMS.txt`。

## r8 相对 r7 的增量（全项目代码审查修复）
- 事件队列 drain 改为带异常兜底并先冲刷设备效果；聊天/屏幕/主动搭话/空闲/设备事件统一走同一 drain 助手；`turn_q` 加有界上限（32）并在满时返回 `queue_full`；停止/冷却、状态机定时器与乱序响应处理加固。
- 本机关闭接口只接受同源请求或正确的管理员令牌；WebSocket 补充 64KB 单帧/累计上限；SurfCore 与模型请求拒绝重定向；诊断导出新增密钥字段脱敏；SQLite 初始化/连接失败回滚。
- 设备层：扫描/连接错误分类，自定义适配器与内置适配器边界校验；ICDevice 扫描超时与错误归一化；设置/后端切换接口校验；设备事件记录不再吞掉异常。
- 打包：插件包补齐 `app/custom_adapters` 与 `ADAPTER-GUIDE.md`，复制长路径支持 `\\\\?\\` 前缀；卫生门禁保留并扩充。
- 前端：离线时禁用控制按钮、不再伪装在线；device 状态单一来源；401 时弹出配对门；历史响应代际守卫，切会话互斥并清空旧消息；模态框焦点陷阱/返回焦点/避免重复关闭误触；播放与凭据重置等路径加固。
- 验证：Spring 227 tests OK；core 34 tests OK；契约 57/12/15 OK；web smoke OK；两个发布 zip 重建并通过卫生门禁。

## r7 相对 r6 的增量
- 修复审查报告 5 个 P3：README 不再硬编码包内条目数（以构建脚本实际输出为准）；CI 改为仓库内自带 `plugin-src/` + 显式 `--source/--dist/--out`，不再假设工作区存在同级 `dsh-chunfeng`；卫生门禁新增裸 9 位标识符检测；诊断导出对整型/浮点长数字同样脱敏，MAC 标识符整体替换为 `<BT-ADDR>`；`tests/test_release.py` 关闭预期 403 的 `HTTPError`，消除 ResourceWarning。
- 公开版重新包含 `custom_adapters/` 与 `ADAPTER-GUIDE.md`；插件构建支持从 `plugin-src/` 就地组装 app/runtime。

## r6 相对 r5 的增量
- 新增可适配设备体系：`custom_adapters/` 自定义适配器目录与 `ADAPTER-GUIDE.md`；设备后端列表动态包含已发现的自定义适配器；`GET /api/device/diagnostics` 脱敏诊断导出与前端「导出诊断信息」按钮；`tools/device_replay.py` 虚拟设备回放工具；示例适配器文档。
- 新增安全/异常并发测试：`tests/test_safety_extra.py`（重复停止幂等、停止后乱序命令被拒、模型输出异常/缺意图不改设备、停止后 AI 意图被忽略）与 `tests/test_custom_adapters.py`（适配器发现/创建/非法跳过/诊断脱敏）。
- 代码组织：脱敏诊断拆到 `chunfeng_m5/diagnostics.py`；前端设备工具拆到 `chunfeng_m5/web/js/device-tools.js`（`window.ChunfengDeviceTools`）。
- 文档：`docs/ARCHITECTURE.md`、`docs/SAFETY-STATE-MACHINE.md`、`docs/EVENT-PROTOCOL.md`。
- CI/发布：`.github/workflows/ci.yml`、`.github/workflows/release.yml`（单测 + web smoke + 打包 + 卫生检查 + SHA256 校验和 + tag 自动 Release）。

## 本次打包前验证
- `python -m unittest discover -s tests -q`：**227 tests OK**。
- `node tests\\web_smoke.mjs`：通过。
- `python tools\\build_public_release.py --out dist/chunfeng-public-release-draft.zip`：公开版 zip（条目数以构建输出为准）。
- `python tools\\build_dsh_plugin.py --source plugin-src --dist dist`：DSH 插件包（文件数以构建输出为准）。
- 两个发布 zip 均通过 `package_hygiene.assert_clean_zip`（构建脚本内置门禁）。

## 当前已知边界（审查重点）
1. 尚未代码签名，也无零代码签名安装器；Windows 可能提示未知发布者/SmartScreen，本包不声称已解决。
2. 便携运行时仅 Windows x64；SurfCore 补丁链在修改版 0.8.9 验证过；Intiface 真机未验证，其他设备未购买，不保证兼容市面所有设备。
3. DSH 插件与旧 SurfCore `chunfeng-web` 扩展不要同时启用；两者都会托管 8765。
4. 许可证：原创代码 MIT；SurfCore 适配文件按上游 MIT 附带原文；默认立绘 `deepseek-maid.jpg` 为 CC BY-NC-SA 4.0（非商业，商用须替换并取得授权）；音效素材未随包分发。
5. 安全模型：停止只由页面右下角红色按钮触发，设备失联/看门狗自动归零；默认强度 20、单条 3000ms、最小间隔 700ms、看门狗 2000ms；不内置语义内容审核。
6. 手机访问默认关闭；开启后仅本机/Tailscale 来源，需配对码，令牌 HttpOnly Cookie，可重置。
7. 设备兼容：目前仅验证 Mock 与 DK-PTPRO；其他型号需自行研究适配。
"""
    files["README-对外审查说明.md"] = readme.encode("utf-8")

    sums = []
    for rel in sorted(files):
        digest = hashlib.sha256(files[rel]).hexdigest()
        sums.append(f"{digest}  {rel}")
    files["SHA256SUMS.txt"] = ("\n".join(sums) + "\n").encode("utf-8")

    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel in sorted(files):
            z.writestr(f"{TOP}/{rel}", files[rel])

    # Hygiene gate for the review bundle itself (text code/docs only).
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import package_hygiene
    package_hygiene.assert_clean_zip(OUT)

    print(f"wrote {OUT} entries={len(files)} bytes={OUT.stat().st_size}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
