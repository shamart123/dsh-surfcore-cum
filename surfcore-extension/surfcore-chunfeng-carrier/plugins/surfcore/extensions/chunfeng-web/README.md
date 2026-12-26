# 春风 · 伴侣网页（SurfCore 扩展 `chunfeng-web`）

这个扩展只负责托管本机的春风 Spring 网页服务：随 SurfCore 检查服务是否健康，没起就自动拉起；服务挂掉后按退避重试；SurfCore 关闭/扩展停用时终止自己拉起的子进程树。它不修改 SurfCore 的人格、记忆或对话，也不负责 `--share` 之外的手机配对；Tailscale 访问仍由春风自身处理。

## 启用

把本目录放到 SurfCore 的 `plugins/surfcore/extensions/chunfeng-web/`。`manifest.json` 默认 `enabled: true`；也可以由 SurfCore 扩展设置在重启后启用。需要重启 DSH / 重新加载 SurfCore 插件才会发现新扩展（Node 插件模块不会热更新）。

## 配置（`~/.dsh/surfcore/extensions.json` → `config["chunfeng-web"]`）

```json
{
  "projectDir": "<你的 chunfeng-m5 目录绝对路径>",
  "port": 8765,
  "python": "",
  "share": false,
  "autoStart": true,
  "db": "",
  "device": ""
}
```

- `projectDir`：春风项目根目录（含 `chunfeng_m5/`）；也可用环境变量 `CHUNFENG_HOME` 指定。
- `python`：留空时按 `CHUNFENG_PYTHON` → 包内/staged 的 `runtime\python\python.exe`（Windows x64，CPython 3.12.10，已含 bleak/WinRT）→ DSH 自带 Python → 项目 `.venv` → PATH 查找。第一次使用包内 runtime 时会把它复制到 `dataDir\runtime\python` 再启动，避免受插件目录权限和长路径影响。
- `share`：默认 `false`；需要手机浏览器访问时在 SurfCore 扩展设置中显式设为 `true`，并先按春风 README 配置 Tailscale。
- `autoStart`：默认 `true`，每 15 秒检查 `/api/state`，不健康时拉起；连续失败会退避。
- `db`、`device`：可选的 `--db` / `--device` 参数；日常使用留空即可。
- 如果 8765 上已有手动启动的春风服务，扩展会把它视为健康并复用，**不会**强行停止它；`/stop` 只停止由本扩展拉起的子进程。

## 路由

由 SurfCore 挂载在 `/dsh-surfcore/ext/chunfeng-web/`：

- `GET /status`：健康状态、是否托管、PID、端口、配置与最近日志。
- `POST /start`：不健康时启动并最多等待 8 秒。
- `POST /stop`：只停止由扩展启动的进程树。
- `POST /restart`：重启由扩展托管的进程。

日常使用不需要调用这些接口，打开 SurfCore（DSH）后春风会自动就绪。
