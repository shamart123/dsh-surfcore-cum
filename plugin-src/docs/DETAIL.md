# 春风·伴侣 DSH 插件说明

## 它解决什么

春风原本是一个独立的本地 Python Web 应用：需要手动启动服务、打开浏览器，并且在分享给别人时还要处理 Python、`bleak` 依赖和启动脚本。这个 DSH 插件把“启动器”放进 DSH：

- **Host 入口**（`index.js`）：托管 Spring 服务进程；默认端口 `8765`；默认数据目录 `%LOCALAPPDATA%\Chunfeng`；进入插件时自动启动，每 15 秒做一次健康检查；退出插件时优雅停机。
- **Client 入口**（`client.js`）：只在 DSH 侧边栏底部注入一个“春风”入口，不替换 DSH 任何界面，也不向浏览器全局注入第二个应用。
- **随包内容**：`app/` 是春风三包（`chunfeng_m5`、`chunfeng_core`、`chunfeng_device`）；`runtime/python/` 是 CPython 3.12.10 embeddable + `bleak` 3.1.0（含 WinRT 依赖）。

## 运行流程

1. DSH 激活插件，Host 检查 `http://127.0.0.1:8765/api/state`。
2. 若已有春风服务健康，直接复用。
3. 否则把插件内的 `runtime/python` 暂存到 `%LOCALAPPDATA%\Chunfeng\runtime\python`，用该 Python 执行 `python -m chunfeng_m5 --port 8765 --no-browser --no-tray`。
4. 等待 `/api/state` 返回健康的设备快照；之后每 15 秒检查，异常退出后按退避策略重试。
5. 用户点击侧边栏“春风”，打开 `http://127.0.0.1:8765/`，之后所有交互在春风自己的网页中完成。

## 与 SurfCore 的关系

插件不要求 SurfCore 才能运行，也不复制 SurfCore：

- 有 SurfCore 时，Spring 通过本机 `pet-api` 使用其人格、记忆和模型；
- 没有 SurfCore 时，Spring 按自身设置回退（需要在春风设置中配置内置 OpenAI 兼容模型；否则聊天/人格能力有限）；
- 如果用户同时装了 `chunfeng-web` SurfCore 扩展并已启动 8765，本插件会识别为外部健康服务，只复用，不会关闭它。

## 安全与退出

- 设备归零和停止逻辑仍全部在 Spring 的 `chunfeng_core` 状态机里；插件不提供任何绕过上限、停止按钮或安全状态机的入口。
- 插件退出（DSH 关闭/禁用）时，会同步请求 `POST /api/admin/shutdown`（带随机管理令牌）；只有返回成功才认为设备已归零，再结束子进程；若失败则保留子进程，避免留下未归零的设备输出。
- 手动停止：在春风网页里点击右下角红色“停止”。
- 分享默认关闭；插件不会自动打开 Tailscale/局域网监听。需要手机访问时，在春风网页设置中自行开启。

## 当前限制（本地插件包）

- 仅支持 Windows x64；仅测试 DSH Web GUI（Electron 桌面端和浏览器 Web 均走 Web 客户端入口）。
- 入口固定打开 `http://127.0.0.1:8765/`；插件配置中的 `port` 只建议开发时用环境变量 `CHUNFENG_PORT` 调试，此时侧边栏入口不会自动改端口。
- 尚未发布 npm 包或自定义插件市场索引；当前通过 `dsh-chunfeng-1.0.1.zip` 解压后的本地目录，经 `plugin_manager install_bundle` 以本地链接方式安装。
- 尚未做代码签名；Windows 可能对未签名分发物提示“未知发布者”。
- 许可证/配图：代码 MIT；示例立绘 `deepseek-maid.jpg` 为 ZipZipPipe 的 CC BY-NC-SA 4.0（非商业）；正式对外发布前需按 `PRIVACY.md`、原项目 README 和第三方声明确认分发许可。

## 验收记录

2026-12-25 已完成本机唯一端到端验收，记录在 `docs/ACCEPTANCE-2026-12-25.md`。验收覆盖：干净安装默认 Mock 与年龄确认、随包 Python 暂存启动、SurfCore 绑定、安全上限、WebSocket 手动震动与按钮停止归零、插件日志中的 spawn 证据、DSH 侧边栏 `chunfeng-open` slot、卸载后 8765 释放，以及重装后恢复用户数据的验证。旧 SurfCore `chunfeng-web` 扩展已在本机停用，避免与 DSH 插件同时守护 8765。

## 卸载与清理

在 DSH 插件管理中禁用或移除本插件；若需要彻底清理本机数据，手动删除 `%LOCALAPPDATA%\Chunfeng`（包含春风数据库、配置、暂存运行时和日志；删除前请备份）。
