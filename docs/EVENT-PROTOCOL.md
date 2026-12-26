# 事件与协议

两条通信链路：**核心 ↔ 前端（HTTP/JSON）**、**核心 ↔ 设备守护（stdio 信封）**。设备链路的信封格式见 `chunfeng_device/protocol.py`，核心事件校验见 `chunfeng_core/protocol.py`。

## 设备守护信封（stdio，`chunfeng_device/protocol.py`）

信封固定字段：

```json
{ "v": 1, "type": "...", "id": "...", "ts": 0, "payload": {}, "reply_to": "..." }
```

核心 → 守护的常见 `type`：

| type | payload | 说明 |
| --- | --- | --- |
| `hello` | 空 | 握手，返回 `ready` |
| `heartbeat` | 空 | 续租，必须 fresh 才能 `arm` |
| `scan` | `{ "duration_ms" }`（100–60000，可选） | 返回 `device.list` |
| `connect` | `{ "device_id" }` | 返回 `device.state` |
| `arm` | 空 | 武装（要求 fresh heartbeat） |
| `set` | `{ "kind", "level", "duration_ms" }` | 落地一条命令 |
| `stop_all` | `{ "reason" }`（限 STOP_ALL_REASONS） | 归零并上报 `stopped` |
| `disconnect` | 空 | 断开并归零 |
| `shutdown` | 空 | 守护退出 |

守护 → 核心常见 `type`：`ready`、`device.list`、`device.state`、`command.result`、`stopped`、`error`。

## 核心事件（`SessionMachine.handle_event`）

| event | data | 结果 |
| --- | --- | --- |
| `device.connected` | 设备信息 | `connected`（在线未开始） |
| `device.disconnected` | 原因 | 归零，进入 `idle` 或保留 stopped |
| `message` | 聊天文本 | 触发模型回合（不直接控制设备） |
| `turn.reply` | 模型输出 | 校验后 `apply_ai_intents` |
| `manual.command` | `{ kind, level, duration_ms }` | 手动接管控制 |
| `stop.system` / `stop.hotkey` | — | 归零并锁定 |
| `watchdog.timeout` | — | 归零并锁定（`watchdog`） |
| `timer.tick` | — | 命令到期/节拍推进 |
| `timer.cooldown_end` | — | 冷却结束 |

## 模型输出校验（`chunfeng_core/protocol.validate_model_output`）

`turn.reply` 必须含 `reply`（1–2000 字）与 `device_intents`（最多 8 条，每条 `{ kind, level 0–100, duration_ms 1–600000 }`），可选 `stage`（初起/靠近/升温/沉浸/回落）与 `voice_cue`（白名单）。不合格整条丢弃，不落地设备。

## 脱敏诊断

`GET /api/device/diagnostics` 返回一份脱敏 JSON（`chunfeng_m5/diagnostics.py`）：设备地址、用户路径、账号、长数字、常见密钥字段都替换为占位符；不包含聊天内容、记忆、模型密钥。前端在设备抽屉/设置页有「导出诊断信息」按钮。
