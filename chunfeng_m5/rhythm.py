"""视频画面运动量 → 设备强度的本地节奏导演。

快层只处理浏览器上报的运动量（0..1），不保存画面、不做内容识别；
输出 1..max_level 的强度与一个便于界面显示的变化阶段。
真正限制强度、下发设备仍走 SessionMachine 的安全状态机。
"""
from __future__ import annotations

import math
from typing import Any


class RhythmDirector:
    def __init__(self) -> None:
        self.motion = 0.0
        self.smoothed = 0.0
        self.intensity = 0
        self.stage = "待机"
        self.playing = False
        self.updated_at = 0

    def reset(self) -> None:
        self.motion = 0.0
        self.smoothed = 0.0
        self.intensity = 0
        self.stage = "待机"
        self.playing = False

    def update(
        self,
        motion: float,
        playing: bool,
        now_ms: int,
        *,
        max_level: int = 20,
    ) -> dict[str, Any]:
        if isinstance(motion, bool) or not isinstance(motion, (int, float)):
            raise ValueError("motion 必须是 0..1 的数字")
        value = float(motion)
        if not math.isfinite(value):
            raise ValueError("motion 必须是有限数字")
        value = max(0.0, min(1.0, value))
        playing = bool(playing)
        max_level = max(1, int(max_level))
        self.motion = value
        self.playing = playing
        self.updated_at = int(now_ms)

        if not playing:
            self.smoothed = 0.0
            self.intensity = 0
            self.stage = "暂停"
        else:
            target = 1.0 + value * (max_level - 1.0)
            alpha = 0.42 if target >= self.smoothed else 0.22
            self.smoothed = self.smoothed + (target - self.smoothed) * alpha
            self.intensity = max(1, min(max_level, int(round(self.smoothed))))
            if value < 0.16:
                self.stage = "轻缓"
            elif value < 0.38:
                self.stage = "起伏"
            elif value < 0.66:
                self.stage = "加快"
            else:
                self.stage = "急促"
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        return {
            "playing": self.playing,
            "motion": round(self.motion, 4),
            "smoothed": round(self.smoothed, 2),
            "intensity": int(self.intensity),
            "stage": self.stage,
            "updated_at": int(self.updated_at),
        }
