"""Build a clean GitHub source archive (no local data, releases or screenshots)."""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import package_hygiene


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / "chunfeng-m5-github-v1.1.3.zip"
TOP = "chunfeng-m5"
SOURCE_DIRS = (
    ".github",
    "chunfeng_core",
    "chunfeng_device",
    "chunfeng_m5",
    "contracts",
    "core_tests",
    "custom_adapters",
    "docs",
    "plugin-src",
    "surfcore-extension",
    "tests",
    "tools",
)
SOURCE_FILES = (
    ".gitignore",
    "ADAPTER-GUIDE.md",
    "CHANGELOG.md",
    "FIRST-RUN-CHECKLIST.md",
    "LICENSE",
    "PRIVACY.md",
    "README.md",
    "THIRD-PARTY-NOTICES.md",
    "requirements.txt",
    "requirements-lock.txt",
    "start_chunfeng.py",
    "安装桌面快捷方式.bat",
    "启动春风.bat",
)
SKIP_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".git",
    "node_modules",
    "data",
    "data-backup-*",
    "backups",
    "install-backups",
    "logs",
    "dist",
    "tts-lab",
    "screenshots",
    "voices",
    "lab",
    "upstream-backup",
    "__MACOSX",
}
SKIP_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".log",
    ".db",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
    ".zip",
    ".wav",
    ".mp3",
    ".bak",
}


def skip(rel: Path) -> bool:
    if any(
        part in SKIP_PARTS or part.startswith("data-backup-") for part in rel.parts
    ):
        return True
    return rel.suffix.lower() in SKIP_SUFFIXES


def io_path(path: Path) -> Path:
    text = str(path)
    if os.name == "nt" and not text.startswith("\\\\?\\") and len(text) >= 240:
        return Path("\\\\?\\" + text)
    return path


def main() -> int:
    files: dict[str, Path] = {}
    for name in SOURCE_FILES:
        path = ROOT / name
        if path.is_file():
            files[name] = io_path(path)
    for dirname in SOURCE_DIRS:
        base = ROOT / dirname
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            rel = path.relative_to(ROOT)
            if skip(rel) or not path.is_file():
                continue
            files[rel.as_posix()] = io_path(path)

    OUT.unlink(missing_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for arc, path in sorted(files.items()):
            zf.write(path, f"{TOP}/{arc}")
    package_hygiene.assert_clean_zip(OUT)
    print(f"wrote {OUT} entries={len(files)} bytes={OUT.stat().st_size}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
