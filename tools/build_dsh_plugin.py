"""Build a clean, self-contained DSH plugin zip from the dsh-chunfeng source tree."""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shutil
import zipfile
from pathlib import Path

import package_hygiene


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
RUNTIME_SOURCE = (
    ROOT
    / "surfcore-extension"
    / "surfcore-chunfeng-carrier"
    / "plugins"
    / "surfcore"
    / "extensions"
    / "chunfeng-web"
    / "runtime"
    / "python"
)
APP_ROOTS = ("chunfeng_core", "chunfeng_device", "chunfeng_m5", "contracts", "custom_adapters")
APP_FILES = (
    "ADAPTER-GUIDE.md",
    "CHANGELOG.md",
    "FIRST-RUN-CHECKLIST.md",
    "LICENSE",
    "PRIVACY.md",
    "README.md",
    "THIRD-PARTY-NOTICES.md",
)


EXCLUDED_DIRS = {
    "__pycache__", ".pytest_cache", ".git", "node_modules", "data",
    "voices", "lab",
}
EXCLUDED_FILES = (
    "*.pyc",
    "*.pyo",
    "*test-out*",
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*.sqlite",
    "*.sqlite3",
    "*.log",
    "*.bak",
    "*.bak-*",
    "share-auth.json",
    "host.json",
    ".DS_Store",
)


def excluded(path: Path, root: Path) -> bool:
    rel = path.relative_to(root)
    if any(part in EXCLUDED_DIRS for part in rel.parts):
        return True
    return any(fnmatch.fnmatch(path.name, pattern) for pattern in EXCLUDED_FILES)


def io_path(path: Path) -> Path:
    """Use the extended-length prefix for deep Windows runtime paths."""
    text = str(path)
    if os.name == "nt" and not text.startswith("\\\\?\\") and len(text) >= 240:
        return Path("\\\\?\\" + text)
    return path


def copy_tree(src: Path, dst: Path, root: Path, counter: list[int]) -> None:
    for item in src.rglob("*"):
        if excluded(item, root):
            continue
        rel = item.relative_to(root)
        target = dst / rel
        source_path = io_path(item)
        target_path = io_path(target)
        if source_path.is_dir():
            target_path.mkdir(parents=True, exist_ok=True)
        elif source_path.is_file():
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, target_path)
            counter[0] += 1


def default_source() -> Path:
    for candidate in (ROOT / "plugin-src", WORKSPACE / "dsh-chunfeng"):
        if (candidate / "package.json").is_file():
            return candidate
    return ROOT / "plugin-src"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=None)
    parser.add_argument("--dist", default=None)
    parser.add_argument("--out", default=None, help="output zip path (overrides --dist)")
    args = parser.parse_args()
    source = Path(args.source).resolve() if args.source else default_source().resolve()
    if args.out:
        zip_path = Path(args.out).resolve()
        dist = zip_path.parent
    else:
        package = json.loads((source / "package.json").read_text(encoding="utf-8"))
        version = str(package.get("version") or "").strip()
        if not version:
            raise SystemExit("source package.json has no version")
        dist = Path(args.dist).resolve() if args.dist else ROOT / "dist"
        zip_path = dist / f"dsh-chunfeng-{version}.zip"
    if not (source / "package.json").is_file():
        raise SystemExit(f"source is not a plugin package: {source}")
    dist.mkdir(parents=True, exist_ok=True)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the build staging directory separate from an extracted/installed copy:
    # Windows locks files in a linked package directory while DSH is running.
    staging = dist / "_dsh-chunfeng-build"
    if staging.exists():
        shutil.rmtree(staging)

    counter = [0]
    copy_tree(source, staging, source, counter)

    # A repo-local plugin-src only carries the DSH host/client entry and docs.
    # Fill app/runtime from this checkout so CI does not depend on a sibling
    # ../dsh-chunfeng directory existing outside the repository.
    app_dir = staging / "app"
    if not app_dir.exists():
        for name in APP_ROOTS:
            src_root = ROOT / name
            if src_root.is_dir():
                copy_tree(src_root, app_dir / name, src_root, counter)
        for name in APP_FILES:
            item = ROOT / name
            if item.is_file():
                target = app_dir / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(io_path(item), io_path(target))
                counter[0] += 1
    runtime_target = staging / "runtime" / "python"
    if not (runtime_target / "python.exe").is_file():
        if not (RUNTIME_SOURCE / "python.exe").is_file():
            raise SystemExit("bundled runtime is missing: " + str(RUNTIME_SOURCE))
        copy_tree(RUNTIME_SOURCE, runtime_target, RUNTIME_SOURCE, counter)

    required = [
        "package.json", "index.js", "client.js", "cordis.patch.yml",
        "app/chunfeng_m5/main.py", "runtime/python/python.exe",
        "runtime/python/python312.zip",
        "runtime/python/Lib/site-packages/winrt/windows/devices/bluetooth/genericattributeprofile/_table.pywinrt",
    ]
    missing = [item for item in required if not io_path(staging / item).exists()]
    if missing:
        raise SystemExit("clean package missing required files: " + ", ".join(missing))

    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            staging_io = io_path(staging)
            for dirpath, dirnames, filenames in os.walk(staging_io):
                dirnames.sort()
                for filename in sorted(filenames):
                    full = io_path(Path(dirpath) / filename)
                    rel = Path(dirpath).relative_to(staging_io)
                    zf.write(full, (rel / filename).as_posix())
            file_count = len(zf.namelist())
        package_hygiene.assert_clean_zip(zip_path)
        print(f"built {zip_path} ({file_count} files, {zip_path.stat().st_size} bytes)")
    except SystemExit:
        zip_path.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(io_path(staging), ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
