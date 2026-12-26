# 设备适配器接入指南

春风通过「适配器」把不同设备的能力映射成统一接口，再交给安全状态机（`chunfeng_core` / `chunfeng_device`）。
本指南说明：统一接口长什么样、内置适配器分别需要什么、如何本地接入一台新设备、以及如何无真机验证。

## 1. 统一接口（`DeviceAdapter`）

任何适配器都是 `chunfeng_device.adapters.DeviceAdapter` 的子类，必须实现：

| 方法 | 含义 | 约束 |
| --- | --- | --- |
| `scan() -> list[dict]` | 发现设备 | 每项需含 `id`、`name`、`kinds`，可带 `battery` |
| `connect(device_id) -> dict` | 建立连接 | 返回与 `scan` 同结构的设备信息 |
| `disconnect()` | 断开 | 应先 `stop_all()` 再断开 |
| `apply(kind, level, duration_ms)` | 下发一条命令 | `kind` 属于该设备 `kinds`；`level` 0–100 |
| `zero(kind)` | 单通道归零 | 命令到期时由守护调用 |
| `get_outputs() -> dict` | 当前硬件输出 | 唯一的事实来源 |
| `stop_all()` | 全部归零 | 安全兜底，必须幂等 |

可选：

- `is_alive() -> bool`：守护每轮用它判断设备是否还活着，默认 `True`。
- `loss_reason() -> str | None`：失联时给出可读原因。
- `diagnostics() -> dict`：返回**脱敏后**的协议明细（服务/特征 UUID、读写结果、命令帧、错误码）。真机地址、密钥、账号不要放进来，导出接口会再次脱敏。

错误统一抛 `AdapterError(message, code)`，`code` 用设备协议的错误码（如 `device_not_connected`、`unsupported_capability`、`invalid_command`）。

## 2. 内置适配器

| backend | 说明 | 需要 |
| --- | --- | --- |
| `mock` | 虚拟设备，`mock-1`，支持 `vibration` / `suction`，记录所有调用 | 无，用于界面演示、单测、回放 |
| `intiface` | Buttplug WebSocket 通用真机 | 手动启动 Intiface Central（默认 `ws://127.0.0.1:12345`） |
| `dk-ptpro` | DK-PTPRO 原生 BLE 直连 | 本机蓝牙 + `bleak`；设备开机后 5 分钟广播窗口内，且未被手机占用 |

`mock` 就是「虚拟设备」：没有真机时，用它跑完整状态机、界面和回放。

## 3. 本地接入一台新设备（自定义适配器）

把下面这个模板放到 `custom_adapters/` 目录（文件名叫 `my_device.py`），重启服务后，设置页「设备后端」就会出现它。

```python
# custom_adapters/my_device.py
from chunfeng_device.adapters import AdapterError, DeviceAdapter

BACKEND = "my-device"          # 小写字母/数字/中划线，1–41 位，不能与内置重名
LABEL = "我的设备（示例）"       # 可选，UI 显示名


class MyDeviceAdapter(DeviceAdapter):
    backend = BACKEND

    def scan(self):
        # 在这里用 bleak / websocket / 串口等发现设备
        return []

    def connect(self, device_id: str):
        # 建立连接并返回设备信息
        raise AdapterError("请先扫描并选择设备", "device_not_connected")

    def disconnect(self):
        self.stop_all()

    def apply(self, kind: str, level: int, duration_ms: int):
        # 下发命令帧
        pass

    def zero(self, kind: str):
        pass

    def get_outputs(self):
        return {}

    def stop_all(self):
        # 幂等归零
        pass

    def diagnostics(self):
        # 可选：脱敏后的协议明细
        return {"protocol": "example", "service_uuid": "0000-xxxx-..."}


def create():
    return MyDeviceAdapter()
```

要点：

- `create()` 必须返回一个 `DeviceAdapter` 实例；`BACKEND` 必须匹配 `^[a-z0-9][a-z0-9_-]{1,40}$`。
- 多个目录可用环境变量 `CHUNFENG_ADAPTER_DIR` 用 `;`（Windows）或 `:` 分隔指定；默认也会读项目下的 `custom_adapters/`。
- 单个适配器文件加载失败只会跳过它，不会拖垮整个设备层；排查时看后端选项有没有出现、以及「导出诊断信息」里的 `adapter_diagnostics`。
- 蓝牙命令帧、特征 UUID、强度范围、停止帧，请从设备的公开协议/抓包整理，并在 `diagnostics()` 里脱敏后返回，方便 AI 帮你核对。

## 4. 安全边界（适配器层不越界）

- 适配器只做「映射 + 落地」，**不做**会话策略、强度上限、冷却、看门狗——这些由 `SafetyGovernor` / `DeviceDaemon` 负责。
- `apply()` 收到的 `level` 已经过安全状态机上限校验；但适配器自己仍应 `min/max` 到 `0–100` 并幂等，作为最后一道保险。
- `stop_all()` 必须是硬兜底：任何异常、断开、到期都要能立刻把硬件归零。

## 5. 无真机回放验证

```bash
# 用 Mock 跑一条完整时序（心跳→扫描→连接→arm→set→到期→停止）
python tools/device_replay.py tests/fixtures/device_replay_sample.json

# 换自定义适配器（会真的走你的 connect/apply 逻辑）
python tools/device_replay.py tests/fixtures/device_replay_sample.json --backend my-device
```

步骤文件格式见 `tools/device_replay.py` 顶部注释；把真实设备的抓包整理成步骤 JSON，即可在无真机时复现时序。
