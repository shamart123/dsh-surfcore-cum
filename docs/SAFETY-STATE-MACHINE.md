# 安全状态机

设备输出**只**由安全状态机决定。任何来源（模型回合、视频节奏、手动命令）都只能提交意图，最终是否落地、何时归零由状态机裁决。

## 状态

`idle → connected → active → stopped / cooldown`，另有关键派生值 `control_owner`（`ai` / `manual`）与 `stop`（停止原因 + `manual_resume_required`）。

- `idle`：设备离线，无输出。
- `connected`：设备在线、已武装，但还没有会话开始，无持续输出。
- `active`：会话进行中，由 `ai` 或 `manual` 一方控制，允许按节流落地命令。
- `stopped`：已归零并锁定，必须手动 resume（`manual_resume_required`）。
- `cooldown`：会话结束后的冷却期（默认 0，可配置），期间不自动开始新会话。

## 安全上限（默认值，见 `chunfeng_core` 的 `DEFAULT_CAPS`）

| 项 | 默认 |
| --- | --- |
| `max_level` | 20（0–100 尺度，上限可调） |
| `max_command_ms` | 3000 |
| `min_interval_ms` | 700 |
| `session_cap_ms` | 1200000（20 分钟）；只累计设备活跃输出时间，聊天/待机不计时，空闲 120 秒归零；到点自动停机并需手动恢复 |
| `cooldown_ms` | 0 |
| `watchdog_ms` | 2000（设备守护看门狗） |

## 停止优先级（任何一条命中即归零并锁止）

1. 用户点「停止」按钮（`button`）。
2. 系统停止 / 服务关闭（`system`）。
3. 看门狗超时（`watchdog`）。
4. 设备失联（`device_disconnected` → 自动归零）。
5. 命令到期（`expire`）；设备连续活跃使用到 `session_cap_ms`（`session_cap`）自动停机，旧 `timer.session_cap` 事件也触发同样停机。
6. 手动接管：接管者显式停止或切换控制权。

停止之后：

- `manual_resume_required = true`：不点恢复，任何 AI/视频/手动意图都会被忽略（`apply_ai_intents` 返回 `False`，`ignored_intents` 递增）。
- 已经排队但尚未落地的命令不会在恢复后偷偷补发；恢复后需重新开始会话。

## 设备守护层（`chunfeng_device/daemon.py`）

- 心跳租约：`arm` 要求一条 fresh heartbeat；租约到期/看门狗超时，守护自己调用 `stop_all()` 硬兜底，并上报 `stopped(reason=watchdog)`。
- 命令到期：`set` 落地后由 `SafetyGovernor` 在到期时调用 `zero(kind)`。
- `stop_all()` 幂等：连点多次、断连重试都保证最终归零，不产生二次输出。
- 适配器层也必须把 `level` 夹到 0–100 且幂等，作为最后一道保险。

## 为什么模型/网络异常不会乱动设备

- 模型输出先过 `protocol.validate_model_output` 格式校验；不合格整条丢弃，只发错误提示，不停止、不归零、不落地。
- 模型超时、API 报错、SurfCore 掉线时，状态机不因此改变状态或直接停止；设备是否输出仍只看「会话是否 active、是否 armed、是否到期、是否命中停止」。
- 手动接管优先：`manual` 控制期间，AI 意图被拒绝。
