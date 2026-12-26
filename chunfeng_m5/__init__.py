"""春风第三阶段 · M5 本机服务、界面、设备守护桥与人格记忆。"""
from __future__ import annotations

import sys
from pathlib import Path

# 优先用包内随附的 chunfeng_core；只有单独打包缺省时才回退到工作区相邻目录。
_HERE = Path(__file__).resolve()
for _candidate in (_HERE.parents[1], _HERE.parents[2] / "chunfeng-core"):
    if (_candidate / "chunfeng_core" / "__init__.py").exists():
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        break

__all__ = ["__version__"]
__version__ = "1.0.2"
