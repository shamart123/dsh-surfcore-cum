# M3 事件队列与同一时刻停止优先（v1 补充）

> 本文补上 `session-state.md` 第 7 节的硬性要求：核心服务用一个串行事件队列处理全部状态变更，
> 同一时间戳有停止类事件和其他事件时，必须先处理停止类事件。

## 1. 队列与入口

- 核心服务只能通过 `EventQueue.submit/submit_batch/drain` 把事件交给 `SessionMachine`；
  不允许在队列之外直接调用 `SessionMachine.handle_event` 改状态。
- `drain()` 对队列中的事件按 `(ts, 停止类优先, 提交顺序)` 稳定排序后串行处理；
  处理前把状态机时钟推进到事件的时间戳（旧时间戳不倒退时钟，按当前时刻处理）。
- `submit_batch(events)` 表示同一入口收到一批事件；每项是 `{event, data?, ts?}`。
  同一批里 `ts` 相同的事件仍按上面的排序规则处理，而不是按到达顺序直接调用状态机。
- 核心服务的 `tick(now)` 只会生成周期性的 `timer.tick`；`timer.tick` 由状态机按设备活跃输出区间累计会话时长并在达到 `session_cap_ms` 时自动停机；`timer.session_cap` 为旧版本兼容事件（核心仍接受并停止 active），`timer.cooldown_end` 仅服务旧持久化数据。

## 2. 什么算「停止类事件」

- 直接停止事件：`watchdog.timeout`、`device.disconnected`，以及页面按钮发送的 `stop.request`。`stop.hotkey`、`ui.disconnected` 仍保留兼容解析但不触发停止；会话到点自动停机由 `timer.tick` 在状态机内完成，`timer.session_cap` 旧事件也会停止 active。
- 用户手动停止入口是 `message` 信封里的 `stop.request`；`chat.send` 无论文本是什么都不属于停止类，聊天始终进入模型用于对话，模型输出也不存在停止字段。
- 其他事件（`message` 的 ping/chat.send/session.start/session.resume/control.set/manual.command、
  `turn.reply`、`device.connected`、`timer.tick`、`timer.cooldown_end`）为非停止类。
- 停止类优先只影响**同一时间戳**的先后；不同时间戳仍按时间先后。停止类事件之间按提交顺序处理。

## 3. 对应向量

[`m3-event-queue-vectors.json`](./m3-event-queue-vectors.json) 用 `EventQueue.submit_batch` + `drain` 跑：
- `PRIO-01`：同一时间戳「session.start 在前、`stop.request`（页面按钮）在后」到达；停止先生效，随后 start 得到 `must_resume_first`。
- `PRIO-02`：同一时间戳「control.set manual 在前、`stop.request`（页面按钮）在后」；停止先生效，随后 control.set 得到 `not_active`。
- `PRIO-03`：同一时间戳「session.start 在前、stop.request 在后」；停止请求先生效，随后 start 得到 `must_resume_first`。
