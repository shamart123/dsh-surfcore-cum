# 春风架构总览

## 分层

```
web/                浏览器前端（index.html / app.js / js/device-tools.js / ambient.js / styles.css）
  └─ HTTP (本机 /static + /api)
chunfeng_m5/        Web 服务层（app.py 状态编排、server.py 路由、diagnostics.py 脱敏诊断、
                    brain.py 模型、surfcore.py 记忆/人格桥接、rhythm.py 视频节奏、store.py 持久化）
  ├─ 设备层（子进程 stdio）
  │    chunfeng_device/  device_client.py 拉起守护进程、daemon.py 守护、adapters.py 适配器、safety.py
  └─ 核心安全状态机
       chunfeng_core/    machine.py SessionMachine、protocol.py 校验、store 契约
```

- **状态机是唯一决策者**：模型、视频节奏、手动接管都只能通过 `SessionMachine` 提交意图，不能绕过它直接改设备。
- **设备是独立子进程**：`chunfeng_device` 以 stdio 守护进程运行，崩溃/看门狗由它自己兜底，不拖垮 Web 服务。
- **适配器只做映射**：BLE/Buttplug 差异收口在 `adapters.py`，上层看到的是统一的 `kinds/level/duration_ms`。

## 关键模块

| 模块 | 职责 | 入口 |
| --- | --- | --- |
| `chunfeng_core/machine.py` | 会话状态机、AI/手动意图、上限与节流、停止优先级 | `SessionMachine` |
| `chunfeng_core/protocol.py` | 事件与模型输出校验 | `validate_*` |
| `chunfeng_device/daemon.py` | 心跳租约、看门狗、命令到期、stdin 信封 | `DeviceDaemon` |
| `chunfeng_device/adapters.py` | mock/intiface/dk-ptpro + 自定义适配器注册 | `create_adapter` |
| `chunfeng_m5/app.py` | 把三者粘起来：线程模型、自动重连、事件桥接 | `ChunfengApp` |
| `chunfeng_m5/diagnostics.py` | 脱敏诊断包 | `build_diagnostics_payload` |
| `chunfeng_m5/server.py` | HTTP 路由 | `ChunfengServer` |
| `web/app.js` | 前端主逻辑 | — |
| `web/js/device-tools.js` | 后端下拉 + 诊断导出（从 app.js 拆出） | `window.ChunfengDeviceTools` |

## 设备接入

新增一台设备看 [ADAPTER-GUIDE.md](../ADAPTER-GUIDE.md)：实现 `DeviceAdapter` 子类放进 `custom_adapters/`，重启后在设置页选它。虚拟设备用 `mock`，回放工具 `tools/device_replay.py`。

## 安全边界

强度上限、单条时长、最小间隔、看门狗、停止优先级、冷却，全部收敛在状态机与守护两层；适配器与前端不持有这些策略。详见 [SAFETY-STATE-MACHINE.md](./SAFETY-STATE-MACHINE.md) 与 [EVENT-PROTOCOL.md](./EVENT-PROTOCOL.md)。
