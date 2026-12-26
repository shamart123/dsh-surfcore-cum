# 春风 DSH 插件验收记录（2026-12-25）

## 对象

- 包：`chunfeng-m5/dist/dsh-chunfeng-0.1.0.zip`（解压目录 `dsh-chunfeng-0.1.0`）。执行主验收时为 213 个文件的干净包；最终仅补入本验收文档后重建为 214 个文件（约 21.8 MiB）。
- 环境：Windows x64，DeepSeek Harness `0.3.0-rc.5`，本机 SurfCore 可提供人格/记忆。
- 安装方式：在干净的 `%LOCALAPPDATA%\Chunfeng` 与释放的 8765 端口下，通过 DSH `plugin_manager install_bundle` 从解压后的本地包安装。
- 为排除竞争，验收前通过 SurfCore 扩展 API 停用了旧的 `chunfeng-web` SurfCore 扩展；这是本机从 SurfCore 扩展迁移到 DSH 插件的明确步骤。

## 主验收：`tools/accept_dsh_plugin.py`

命令：

```text
python tools/accept_dsh_plugin.py --port 8765 \
  --expect-python "%LOCALAPPDATA%\Chunfeng\runtime\python\python.exe" \
  --plugin-log "%LOCALAPPDATA%\Chunfeng\dsh-chunfeng-plugin.log" \
  --package-dir dist\dsh-chunfeng-0.1.0 --require-spawn-log
```

结果：`ACCEPTANCE: PASS`（退出码 0）。

| 检查项 | 结果 | 关键证据 |
|---|---|---|
| 服务健康 | PASS | `POST/GET /api/state` 在 `127.0.0.1:8765` 可达 |
| 首次运行年龄门 | PASS | 页面包含 `ageGate`、18+ 确认按钮与设备选择 |
| 页面标题 | PASS | 标题包含“春风·伴侣” |
| 年龄门初始状态 | PASS | 干净安装 `age_confirmed=False` |
| 默认设备后端 | PASS | `settings.device_backend='mock'` |
| 安全上限 | PASS | `max_level=20`，`max_command_ms=3000`，`min_interval_ms=700`，`watchdog_ms=2000`，`cooldown_ms=0` |
| SurfCore 绑定 | PASS | `brain.source='surfcore'`，`available=True` |
| 单监听 | PASS | 8765 只有插件启动的 PID 监听 |
| 托管 Python | PASS | 进程 exe 为 `%LOCALAPPDATA%\Chunfeng\runtime\python\python.exe` |
| 托管命令 | PASS | `python -m chunfeng_m5 --port 8765 --no-browser --no-tray` |
| 无默认分享 | PASS | 命令行不含 `--share` |
| 插件 spawn 证据 | PASS | 插件日志记录了同一个 PID 的 `spawned` 记录 |
| 年龄确认落盘 | PASS | POST 后 `age_confirmed=True` |
| Mock 设备可用 | PASS | `mock-1` 已连接并暴露 `vibration`/`suction` |
| 手动启动 | PASS | `control_owner='manual'` |
| 手动震动输出 | PASS | `outputs.vibration=5` |
| 按钮停止归零 | PASS | 停止后状态 `stopped`，输出 `vibration=0, suction=0` |
| 包体清洁 | PASS | 无个人路径、数据库、日志；无 `__pycache__`/测试产物 |

## 补充验收

- **DSH 侧边栏 slot**：`cordis_inspect` 查询 `client / Slots / listSubTree(root=sidebar.footer.action)`，`occupants` 中存在 `id='chunfeng-open'`、`active=true`、`order=10`。
- **卸载释放**：`plugin_manager remove_bundle dsh-chunfeng` 返回 `application: applied`；随后 3 秒内 8765 监听数为 0，托管 PID 消失；插件日志记录 `[supervisor] disposed after graceful device-zero shutdown` 与进程退出。
- **重装与数据恢复**：重新安装后，服务再次以 `%LOCALAPPDATA%\Chunfeng\runtime\python\python.exe` 启动（最终重建包安装后的 PID 11488）；从验收前备份恢复用户数据库后读取到 1 个会话、548 条消息，`settings.device_backend='dk-ptpro'`，`brain.source='surfcore'`。验收用的临时新库没有覆盖用户历史。
- **构建产物**：`chunfeng-m5/tools/build_dsh_plugin.py` 构建出的干净 zip 不含 `__pycache__`、`*.pyc`、`test-out*`、数据库、日志或运行时数据。

## 未包含在本机验收中的项目

- 未做代码签名，Windows 对未签名分发物仍可能提示未知发布者；本包目前按本地目录/zip 分发，未上传 npm。
- 未对 Intiface Central 与其他实体设备做新的实机遍历；本次验收设备路径为默认 Mock 与既有 DK-PTPRO 数据兼容性。
- 未在第二台物理电脑上重复执行；本记录是“单台机器唯一端到端验收”。
