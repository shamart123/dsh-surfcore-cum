"""Per-user data locations for Spring.

The application files may be installed read-only or inside a plugin bundle;
writable data (SQLite, portraits, pairing secrets) belongs in the user profile.
CHUNFENG_DATA_DIR overrides the location for tests and portable installs.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

APP_DIR_NAME = "Chunfeng"
LEGACY_DIR_NAME = "data"


def user_data_dir() -> Path:
    override = os.environ.get("CHUNFENG_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return (Path(base) / APP_DIR_NAME).resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return (Path(xdg) / "chunfeng").resolve()
    return (Path.home() / ".local" / "share" / "chunfeng").resolve()


def default_db_path() -> Path:
    return user_data_dir() / "chunfeng.db"


def default_share_state_path() -> Path:
    return user_data_dir() / "share-auth.json"


def migrate_legacy_data(project_root: str | Path | None = None) -> bool:
    """Copy a pre-release project/data/chunfeng.db into the user data dir once.

    Never deletes or overwrites existing user data; a marker file prevents
    resurrecting an old database after the user clears the new one.
    """
    if os.environ.get("CHUNFENG_DATA_DIR", "").strip():
        return False
    if project_root is None:
        project_root = Path(__file__).resolve().parents[1]
    legacy = Path(project_root) / LEGACY_DIR_NAME
    legacy_db = legacy / "chunfeng.db"
    target_dir = user_data_dir()
    marker = target_dir / ".legacy-migrated"
    if marker.exists() or not legacy_db.is_file():
        return False
    target_dir.mkdir(parents=True, exist_ok=True)
    target_db = target_dir / "chunfeng.db"
    if not target_db.exists():
        shutil.copy2(legacy_db, target_db)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(legacy_db) + suffix)
            destination_sidecar = Path(str(target_db) + suffix)
            if sidecar.is_file() and not destination_sidecar.exists():
                shutil.copy2(sidecar, destination_sidecar)
        for item in (legacy / "portraits").glob("*") if (legacy / "portraits").is_dir() else ():
            if item.is_file():
                portraits = target_dir / "portraits"
                portraits.mkdir(parents=True, exist_ok=True)
                destination = portraits / item.name
                if not destination.exists():
                    shutil.copy2(item, destination)
    marker.write_text("migrated\n", encoding="utf-8")
    return target_db.exists()
