"""Build a draft public release bundle without personal data or lab assets.

The bundle now carries a pinned Windows x64 embeddable Python 3.12.10 runtime
and bleak 3.1.0 wheels extracted into its site-packages. It still does NOT
include a signed Windows installer or an automatic SurfCore core patcher.
Run the clean-extract check before calling it a finished public release.
"""
from __future__ import annotations

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import argparse
import fnmatch

import package_hygiene

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
OUT = WORKSPACE / "chunfeng-public-release-draft.zip"
PREFIX = "chunfeng-public-release"

EXCLUDE_PARTS = {"__pycache__", ".pytest_cache", "lab", "voices", "docs", "data"}
EXCLUDE_NAMES = {"host.json", "share-auth.json"}
EXCLUDE_SUFFIXES = {".pyc", ".log", ".zip", ".exe", ".db", ".db-wal", ".db-shm"}
EXCLUDE_NAME_PATTERNS = (
    "m5-*.json", "*-test-*.json", "test-out*", "*-test-*.txt", "*-out.txt",
)


def app_files():
    roots = ["chunfeng_m5", "chunfeng_core", "chunfeng_device", "contracts", "custom_adapters"]
    files = [p for r in roots for p in (ROOT / r).rglob("*") if p.is_file()]
    files += [ROOT / "README.md", ROOT / "ADAPTER-GUIDE.md", ROOT / "FIRST-RUN-CHECKLIST.md", ROOT / "CHANGELOG.md", ROOT / "requirements.txt", ROOT / "start_chunfeng.py"]
    files += [ROOT / "LICENSE", ROOT / "PRIVACY.md", ROOT / "THIRD-PARTY-NOTICES.md"]
    files += [ROOT / "启动春风.bat", ROOT / "安装桌面快捷方式.bat"]
    shortcut = ROOT / "tools" / "create_desktop_shortcut.ps1"
    if shortcut.is_file():
        files.append(shortcut)
    for p in files:
        rel = p.relative_to(ROOT)
        if any(part in EXCLUDE_PARTS for part in rel.parts):
            continue
        if p.name in EXCLUDE_NAMES or p.suffix.lower() in EXCLUDE_SUFFIXES:
            continue
        if any(fnmatch.fnmatch(p.name, pat) for pat in EXCLUDE_NAME_PATTERNS):
            continue
        yield p, Path("chunfeng-m5") / rel


def extension_files():
    carrier = ROOT / "surfcore-extension" / "surfcore-chunfeng-carrier"
    # Only the extension entry and the explicitly required carrier patch files.
    ext = carrier / "plugins" / "surfcore" / "extensions" / "chunfeng-web"
    for p in ext.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts:
            yield p, Path("surfcore-carrier") / p.relative_to(carrier)
    for name in ("pet-chat.js", "pet-purpose.js", "pet-api.js", "index.js", "client.js", "extensions.js", "memory-card.js"):
        p = carrier / "plugins" / "surfcore" / "lib" / name
        yield p, Path("surfcore-carrier") / "plugins" / "surfcore" / "lib" / name
    p = carrier / "src" / "bridge.js"
    yield p, Path("surfcore-carrier") / "src" / "bridge.js"
    # Include the extension README only; upstream backups and personal portraits stay out.
    readme = carrier / "PUBLIC-INSTALL.md"
    if readme.is_file():
        yield readme, Path("surfcore-carrier") / "PUBLIC-INSTALL.md"
    upstream_license = carrier / "UPSTREAM-LICENSE.txt"
    if upstream_license.is_file():
        yield upstream_license, Path("surfcore-carrier") / "UPSTREAM-LICENSE.txt"
    installer = ROOT / "tools" / "install_surfcore_carrier.py"
    yield installer, Path("install_surfcore_carrier.py")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(OUT), help="output zip path")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    entries = list(app_files()) + list(extension_files())
    seen = set()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as zf:
        readme = ROOT / "tools" / "PUBLIC-RELEASE-README.md"
        zf.write(readme, f"{PREFIX}/README.md")
        for name in ("LICENSE", "PRIVACY.md", "THIRD-PARTY-NOTICES.md", "FIRST-RUN-CHECKLIST.md", "CHANGELOG.md"):
            p = ROOT / name
            if p.is_file():
                zf.write(p, f"{PREFIX}/{name}")
        for p, rel in entries:
            arc = f"{PREFIX}/{rel.as_posix()}"
            if arc in seen:
                continue
            seen.add(arc)
            zf.write(p, arc)
        entry_count = len(zf.namelist())
    try:
        package_hygiene.assert_clean_zip(out)
    except SystemExit:
        out.unlink(missing_ok=True)
        raise
    print(f"wrote {out} entries={entry_count} bytes={out.stat().st_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
