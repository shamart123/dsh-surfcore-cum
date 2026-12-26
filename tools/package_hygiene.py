"""Release hygiene checks shared by the clean package builders.

The builders must fail closed when a package contains personal paths, API-key
shaped secrets, QQ/UID-shaped example identifiers, or test output leftovers.
"""
from __future__ import annotations

import re
import stat
import zipfile
from pathlib import Path


TEXT_SUFFIXES = {
    ".md", ".txt", ".json", ".js", ".mjs", ".cjs", ".yml", ".yaml", ".html",
    ".htm", ".css", ".py", ".ps1", ".bat", ".cmd", ".svg", ".xml", ".toml",
    ".ini", ".cfg", ".csv",
}
SKIP_SUFFIXES = {
    ".exe", ".dll", ".pyd", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico",
    ".zip", ".whl", ".ttf", ".woff", ".woff2", ".pdf", ".pyc", ".pyo",
}

PATTERNS = [
    (
        "personal Windows profile path",
        re.compile(r"(?i)\b[A-Z]:[\\/]+Users[\\/]+(?![<{%$])([A-Za-z0-9._-]+)"),
    ),
    (
        "API-key-shaped secret",
        re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    ),
    (
        "QQ/UID-shaped example identifier",
        re.compile(
            r"(?:QQ|ownerUin|ownerQQ|群号|biliMid|B站\s*UID)"
            r"[^\n]{0,24}?(?<![0-9])[0-9]{6,11}(?![0-9])"
        ),
    ),
    (
        "bare 9-digit identifier",
        # URL paths, artwork filenames and hashes contain 9-digit runs with
        # adjacent letters or separators; a standalone 9-digit token is the
        # shape an unlabelled QQ/UID number takes in prose or config.
        re.compile(r"(?<![0-9A-Za-z/_-])[0-9]{9}(?![0-9A-Za-z/_-])"),
    ),
]


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="ignore")


def scan_text(name: str, text: str) -> list[str]:
    problems: list[str] = []
    for label, pattern in PATTERNS:
        for match in pattern.finditer(text):
            snippet = match.group(0).replace("\n", " ")[:120]
            problems.append(f"{name}: {label}: {snippet}")
    return problems


def scan_zip(zip_path: Path) -> list[str]:
    problems: list[str] = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            normalized = name.replace("\\", "/")
            parts = normalized.split("/")
            if (
                normalized.startswith("/")
                or re.match(r"^[A-Za-z]:", normalized)
                or ".." in parts
                or "\x00" in normalized
            ):
                problems.append(f"{name}: unsafe archive member path")
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                problems.append(f"{name}: symlink in release package")
                continue
            lower = name.lower()
            base = parts[-1].lower()
            if base.startswith("test-out") or base.endswith((".db", ".db-wal", ".db-shm", ".log")):
                problems.append(f"{name}: forbidden artifact in release package")
                continue
            if base in {"share-auth.json", "host.json"}:
                problems.append(f"{name}: user/secret state in release package")
                continue
            suffix = Path(name).suffix.lower()
            if suffix in SKIP_SUFFIXES:
                continue
            if info.file_size > 20_000_000:
                with zf.open(info) as stream:
                    head = stream.read(4_000_000)
                    stream.seek(max(0, info.file_size - 4_000_000))
                    tail = stream.read(4_000_000)
                problems.extend(scan_text(name, _decode(head + b"\n" + tail)))
            else:
                problems.extend(scan_text(name, _decode(zf.read(info))))
    return problems


def assert_clean_zip(zip_path: Path) -> None:
    problems = scan_zip(zip_path)
    if problems:
        raise SystemExit("release hygiene check failed:\n" + "\n".join(problems[:50]))
