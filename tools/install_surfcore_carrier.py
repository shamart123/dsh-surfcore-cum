"""Install, inspect, and roll back the Spring (chunfeng) SurfCore carrier patch.

This script only touches the explicit carrier file list and the chunfeng-web
extension directory. Every run creates a checksummed backup first; if syntax or
compatibility checks fail after installation, the changes are rolled back
automatically.

Usage:
  python install_surfcore_carrier.py check   [--surfcore PATH]
  python install_surfcore_carrier.py install [--surfcore PATH] [--force] [--dry-run]
  python install_surfcore_carrier.py rollback [--backup DIR] [--surfcore PATH]
  python install_surfcore_carrier.py list-backups
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SUPPORTED_VERSION = "0.8.9"
LIB_FILES = [
    "pet-chat.js",
    "pet-purpose.js",
    "pet-api.js",
    "index.js",
    "client.js",
    "extensions.js",
    "memory-card.js",
]
EXTENSION_REL = Path("plugins/surfcore/extensions/chunfeng-web")
REQUIRED_MARKERS = {
    "plugins/surfcore/lib/pet-chat.js": ["carrier === 'chunfeng'", "voice_cue", "sessionId", "importConversationMemory"],
    "plugins/surfcore/lib/pet-api.js": ["/screen/chat", "/history/clear", "/memory/import"],
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_tree(src: Path, dst: Path) -> None:
    """Copy an extension tree, using robocopy on Windows for long-path safety."""
    if os.name == "nt":
        robocopy = shutil.which("robocopy")
        if robocopy:
            result = subprocess.run(
                [robocopy, str(src), str(dst), "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP",
                 "/XD", "__pycache__", ".git", "/XF", "*.pyc"],
                capture_output=True, text=True, timeout=300,
            )
            if result.returncode < 8:
                return
            raise RuntimeError(f"robocopy failed ({result.returncode}): {(result.stderr or result.stdout).strip()}")
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def find_layout() -> tuple[Path, Path, str]:
    """Return (carrier payload dir, project dir, layout label)."""
    here = Path(__file__).resolve()
    repo_root = here.parents[1]
    repo_carrier = repo_root / "surfcore-extension" / "surfcore-chunfeng-carrier"
    if repo_carrier.is_dir():
        project = repo_root
        if not (project / "chunfeng_m5").is_dir() and (repo_root / "chunfeng-m5" / "chunfeng_m5").is_dir():
            project = repo_root / "chunfeng-m5"
        return repo_carrier, project, "repo"
    release_root = here.parent
    release_carrier = release_root / "surfcore-carrier"
    if release_carrier.is_dir():
        return release_carrier, release_root / "chunfeng-m5", "release"
    raise SystemExit(f"找不到补丁负载目录：{repo_carrier} 或 {release_carrier}")


def is_surfcore_dir(path: Path) -> bool:
    return (
        (path / "plugins" / "surfcore" / "lib" / "pet-chat.js").is_file()
        and (path / "src" / "bridge.js").is_file()
    )


def candidate_surfcore_dirs() -> list[Path]:
    cands: list[Path] = []
    for env_name in ("SURFCORE_HOME", "SURFCORE_DIR"):
        val = os.environ.get(env_name)
        if val:
            cands.append(Path(val).expanduser())
    home = Path.home()
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        appdata = os.environ.get("APPDATA")
        if local:
            cands += [Path(local) / "Programs" / "SurfCore", Path(local) / "SurfCore"]
        if appdata:
            cands += [Path(appdata) / "SurfCore"]
        cands += [Path("C:/SurfCore"), home / "Apps" / "SurfCore", home / "SurfCore"]
    else:
        cands += [home / "SurfCore", home / "apps" / "SurfCore", home / ".local" / "share" / "SurfCore", Path("/opt/SurfCore")]
    seen: set[str] = set()
    out: list[Path] = []
    for c in cands:
        try:
            key = os.path.normcase(str(c.resolve()))
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def locate_surfcore(explicit: str | None) -> Path:
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not is_surfcore_dir(root):
            raise SystemExit(f"不是有效的 SurfCore 目录（缺少 plugins/surfcore/lib/pet-chat.js 或 src/bridge.js）：{root}")
        return root
    for c in candidate_surfcore_dirs():
        if is_surfcore_dir(c):
            return c.resolve()
    raise SystemExit(
        "找不到 SurfCore。请用 --surfcore 指定 SurfCore 根目录，"
        "例如：--surfcore \"C:\\Users\\你\\Apps\\SurfCore\""
    )


def default_backup_root(project: Path) -> Path:
    """Keep rollback data beside the Spring project so it is easy to find and
    is writable even when the DSH sandbox denies access to AppData."""
    return project / "install-backups"


def surfcore_version(root: Path) -> str:
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8-sig"))
        return str(data.get("version") or "unknown")
    except Exception:
        return "unknown"


def payload_files(carrier: Path) -> list[tuple[Path, Path]]:
    items: list[tuple[Path, Path]] = []
    lib_root = carrier / "plugins" / "surfcore" / "lib"
    for name in LIB_FILES:
        src = lib_root / name
        if not src.is_file():
            raise SystemExit(f"补丁负载缺少文件：{src}")
        items.append((src, Path("plugins/surfcore/lib") / name))
    bridge = carrier / "src" / "bridge.js"
    if not bridge.is_file():
        raise SystemExit(f"补丁负载缺少文件：{bridge}")
    items.append((bridge, Path("src/bridge.js")))
    return items


def validate_installed(root: Path) -> list[str]:
    problems: list[str] = []
    for rel, markers in REQUIRED_MARKERS.items():
        p = root / rel
        if not p.is_file():
            problems.append(f"缺少 {rel}")
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for marker in markers:
            if marker not in text:
                problems.append(f"{rel} 缺少标记 {marker!r}")
    for rel in ("plugins/surfcore/lib/pet-purpose.js", "plugins/surfcore/lib/index.js",
                "plugins/surfcore/lib/client.js", "plugins/surfcore/lib/extensions.js",
                "plugins/surfcore/lib/memory-card.js", "src/bridge.js"):
        if not (root / rel).is_file():
            problems.append(f"缺少 {rel}")
    ext = root / EXTENSION_REL
    for name in ("index.js", "manifest.json"):
        if not (ext / name).is_file():
            problems.append(f"缺少扩展文件 {EXTENSION_REL.as_posix()}/{name}")
    return problems


def node_check(paths: list[Path]) -> list[str]:
    node = shutil.which("node")
    if not node:
        return ["未找到 node，跳过 JS 语法检查"]
    problems: list[str] = []
    for p in paths:
        if p.suffix.lower() != ".js":
            continue
        result = subprocess.run([node, "--check", str(p)], capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            problems.append(f"语法检查失败 {p}: {detail[-1] if detail else 'exit ' + str(result.returncode)}")
    return problems


def tree_matches(payload: Path, target: Path) -> bool:
    """负载中的每个文件都在目标里且内容一致；目标多出的缓存/旧文件不阻止跳过。"""
    if not target.is_dir():
        return False
    for src in payload.rglob("*"):
        if not src.is_file():
            continue
        dst = target / src.relative_to(payload)
        if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            return False
        if sha256_file(dst) != sha256_file(src):
            return False
    return True


def make_backup(root: Path, backup_root: Path, files: list[tuple[Path, Path]], extension_target: Path | None) -> Path:
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = backup_root / f"surfcore-{stamp}"
    n = 1
    while dest.exists():
        n += 1
        dest = backup_root / f"surfcore-{stamp}-{n}"
    dest.mkdir(parents=True)
    manifest = {
        "format": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "surfcore": str(root),
        "surfcore_version": surfcore_version(root),
        "files": [],
        "extension": None,
    }
    for src, rel in files:
        target = root / rel
        entry = {"path": rel.as_posix(), "existed": target.is_file()}
        if target.is_file():
            backup = dest / "files" / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            entry["backup"] = (Path("files") / rel).as_posix()
            entry["sha256_before"] = sha256_file(target)
        manifest["files"].append(entry)
    if extension_target is not None:
        if extension_target.is_dir():
            backup = dest / "extension" / extension_target.name
            copy_tree(extension_target, backup)
            manifest["extension"] = {
                "path": EXTENSION_REL.as_posix(),
                "existed": True,
                "backup": (Path("extension") / extension_target.name).as_posix(),
            }
        else:
            manifest["extension"] = {"path": EXTENSION_REL.as_posix(), "existed": False}
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest


def install(args: argparse.Namespace) -> int:
    carrier, project, _layout = find_layout()
    root = locate_surfcore(args.surfcore)
    version = surfcore_version(root)
    if not version.startswith(SUPPORTED_VERSION) and not args.force:
        raise SystemExit(
            f"SurfCore 版本为 {version}，本补丁只验证过 {SUPPORTED_VERSION}（修改链）。"
            "请先备份并确认兼容，或用 --force 强制继续。"
        )
    files = payload_files(carrier)
    payload_ext = carrier / EXTENSION_REL
    if not (payload_ext / "index.js").is_file():
        raise SystemExit(f"补丁负载缺少扩展：{payload_ext}")

    print(f"SurfCore: {root} (version {version})")
    print("将安装/更新以下文件：")
    files_to_replace: list[tuple[Path, Path]] = []
    for src, rel in files:
        target = root / rel
        same = target.is_file() and sha256_file(target) == sha256_file(src)
        print(f"  {'=' if same else '>'} {rel.as_posix()}")
        if not same:
            files_to_replace.append((src, rel))
    ext_target = root / EXTENSION_REL
    ext_same = tree_matches(payload_ext, ext_target)
    print(f"  {'=' if ext_same else '>'} {EXTENSION_REL.as_posix()}/ (扩展目录；运行时会暂存在数据目录)")
    if args.dry_run:
        print(f"dry-run：{len(files_to_replace)} 个核心文件会变化；扩展目录{'相同' if ext_same else '会更新'}。")
        return 0
    if not files_to_replace and ext_same:
        print("补丁已经是最新，无需改动文件，也不创建备份。")
        return 0

    backup = make_backup(
        root,
        Path(args.backup_dir).expanduser().resolve() if args.backup_dir else default_backup_root(project),
        files_to_replace,
        ext_target if not ext_same else None,
    )
    print(f"备份已写入：{backup}")

    try:
        for src, rel in files_to_replace:
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        if not ext_same:
            ext_target.mkdir(parents=True, exist_ok=True)
            copy_tree(payload_ext, ext_target)
        # 更新 manifest 里的来源/结果哈希，便于日后核对。
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        for entry in manifest["files"]:
            target = root / entry["path"]
            entry["sha256_after"] = sha256_file(target)
        if manifest.get("extension") is not None:
            manifest["extension"]["sha256_after_index"] = sha256_file(ext_target / "index.js")
        (backup / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        problems = validate_installed(root)
        js_paths = [root / rel for _src, rel in files] + [ext_target / "index.js"]
        problems += [p for p in node_check(js_paths) if not p.startswith("未找到 node")]
        if problems:
            print("安装后校验失败，自动回滚：")
            for p in problems:
                print(f"  - {p}")
            restore_backup(root, backup)
            return 1
        print("安装完成：文件哈希、春风载体标记和 node --check 校验通过。")
        print("若 SurfCore 正在运行，请重启/重载 SurfCore 后确认 chunfeng-web 扩展和载体能力；"
              "配置与数据不会被本脚本改动。")
        return 0
    except Exception:
        print("安装过程中出现异常，正在回滚……", file=sys.stderr)
        try:
            restore_backup(root, backup)
        except Exception as exc:  # pragma: no cover
            print(f"回滚也失败，请手工使用备份 {backup}: {exc}", file=sys.stderr)
        raise


def restore_backup(root: Path, backup: Path) -> None:
    manifest_path = backup / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"备份不完整，缺少 manifest.json：{backup}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    recorded_root = manifest.get("surfcore")
    if recorded_root and os.path.normcase(str(root)) != os.path.normcase(str(Path(recorded_root))):
        raise SystemExit(f"备份来自另一个 SurfCore 目录：{recorded_root}，当前为 {root}")
    for entry in manifest.get("files", []):
        target = root / entry["path"]
        if entry.get("existed"):
            backup_file = backup / entry["backup"]
            expected = entry.get("sha256_before")
            if not backup_file.is_file() or (expected and sha256_file(backup_file) != expected):
                raise SystemExit(f"备份文件校验失败：{backup_file}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_file, target)
        elif target.exists():
            target.unlink()
    ext_entry = manifest.get("extension")
    if ext_entry is None:
        return
    ext_target = root / (ext_entry.get("path") or EXTENSION_REL.as_posix())
    if ext_entry.get("existed"):
        backup_ext = backup / ext_entry["backup"]
        if not backup_ext.is_dir():
            raise SystemExit(f"备份扩展目录不存在：{backup_ext}")
        if ext_target.exists():
            shutil.rmtree(ext_target)
        copy_tree(backup_ext, ext_target)
    elif ext_target.exists():
        shutil.rmtree(ext_target)


def rollback(args: argparse.Namespace) -> int:
    _carrier, project, _layout = find_layout()
    backup_root = Path(args.backup_dir).expanduser().resolve() if args.backup_dir else default_backup_root(project)
    if args.backup:
        backup = Path(args.backup).expanduser().resolve()
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        root = locate_surfcore(args.surfcore or manifest.get("surfcore"))
    else:
        backups = sorted(p for p in backup_root.glob("surfcore-*") if (p / "manifest.json").is_file())
        if not backups:
            raise SystemExit(f"没有找到备份：{backup_root}")
        backup = backups[-1]
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        root = locate_surfcore(args.surfcore or manifest.get("surfcore"))
    restore_backup(root, backup)
    print(f"已回滚到备份：{backup}")
    return 0


def check(args: argparse.Namespace) -> int:
    carrier, _project, _layout = find_layout()
    root = locate_surfcore(args.surfcore)
    files = payload_files(carrier)
    print(f"SurfCore: {root} (version {surfcore_version(root)})")
    diff = 0
    for src, rel in files:
        target = root / rel
        same = target.is_file() and sha256_file(target) == sha256_file(src)
        print(f"  {'OK' if same else 'DIFF'} {rel.as_posix()}")
        diff += 0 if same else 1
    problems = validate_installed(root)
    if problems:
        print("兼容性检查：")
        for p in problems:
            print(f"  - {p}")
    else:
        print("兼容性检查：通过")
    print(f"与补丁负载不同的核心文件数：{diff}")
    return 0 if not problems and diff == 0 else 2


def list_backups(args: argparse.Namespace) -> int:
    _carrier, project, _layout = find_layout()
    backup_root = Path(args.backup_dir).expanduser().resolve() if args.backup_dir else default_backup_root(project)
    found = sorted(p for p in backup_root.glob("surfcore-*") if (p / "manifest.json").is_file())
    if not found:
        print(f"没有备份：{backup_root}")
        return 0
    for p in found:
        m = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
        print(f"{p}\t{m.get('created_at')}\t{m.get('surfcore_version')}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="春风 SurfCore 载体补丁安装/检查/回滚")
    parser.add_argument("action", choices=["check", "install", "rollback", "list-backups"])
    parser.add_argument("--surfcore", help="SurfCore 根目录（含 src/bridge.js）")
    parser.add_argument("--backup-dir", help="备份根目录（默认用户数据目录下的 install-backups）")
    parser.add_argument("--backup", help="rollback 时指定具体备份目录")
    parser.add_argument("--force", action="store_true", help="跳过 SurfCore 版本检查")
    parser.add_argument("--dry-run", action="store_true", help="只列出将改动的文件")
    args = parser.parse_args()
    if args.action == "install":
        return install(args)
    if args.action == "rollback":
        return rollback(args)
    if args.action == "check":
        return check(args)
    return list_backups(args)


if __name__ == "__main__":
    raise SystemExit(main())
