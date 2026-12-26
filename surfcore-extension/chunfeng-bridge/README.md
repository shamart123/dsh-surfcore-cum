# 春风桥（chunfeng-bridge）— SurfCore 扩展

这是一个**只读桥接插件**：把 SurfCore 当前启用的人格卡文字与记忆卡摘要写成一份本机 JSON 快照，供春风项目读取。它不修改角色、不写 SurfCore 记忆、不接管消息发送、不调用设备。

## 它做什么

- 立即刷新一次，并每 15 秒（可配置）刷新：
  - 当前人格卡：`resolvePersonaFile` 解析出的人设正文；
  - 当前记忆卡：`memoryCardPromptBlock` 的全量记忆块与 `memoryCardSnapshot` 的统计；
  - 失败时也会写出带 `ok:false` 与 `warning` 的快照。
- 注册三个只读/刷新路由：
  - `GET /chunfeng-bridge/current`
  - `GET /chunfeng-bridge/health`
  - `POST /chunfeng-bridge/refresh`
- 默认关闭：`manifest.enabled=false`，只有复制到 SurfCore 的运行目录并启用后才会加载。

## 安装到 SurfCore

1. 找到本机 SurfCore 的扩展目录（通常为 `%USERPROFILE%\.dsh\surfcore\plugins\surfcore\extensions\`，以你的 SurfCore 实际安装路径为准）。
2. 把整个 `chunfeng-bridge/` 目录复制进去，保留 `manifest.json` 与 `index.js`。
3. 在 SurfCore 的扩展管理里启用 `chunfeng-bridge`，或重启 SurfCore 让插件加载。
4. 确认 SurfCore 的默认快照路径是 `~/.dsh/surfcore/pet/chunfeng-bridge.json`（可用 `CHUNFENG_SURFCORE_SNAPSHOT` 改路径，春风软件要读同一路径）。

> 这个仓库不会自动改你的 SurfCore 安装目录；复制和启用是明确的手动步骤，避免在未经确认时动到聊天人格/记忆配置。

## 环境变量

路径只从环境变量或默认值读取，不拼进 `eval`，不读取工作区里的秘密文件。

- `CHUNFENG_SURFCORE_SNAPSHOT`：快照 JSON 的完整路径；
- `CHUNFENG_BRIDGE_DIR`：快照目录（与上一个二选一）；
- `CHUNFENG_BRIDGE_INTERVAL_MS`：刷新间隔毫秒，默认 `15000`，下限 `3000`。

## 怎样算成功

- 启用后 SurfCore 扩展页显示健康/已加载；
- `~/.dsh/surfcore/pet/chunfeng-bridge.json` 存在且 `ok:true`，里面有 `persona` 文本；
- 春风软件设置页显示“SurfCore 当前角色/记忆卡”来源，对话里能体现人格卡；删除/停用 SurfCore 后，软件自动退回内置大肥鱼并在设置页显示原因，不会崩溃。

## 边界

- **只读**：不修改 SurfCore 的角色、记忆、会话或动态；
- **不替代兜底**：SurfCore 不可用/未启用/扩展未加载/快照过期时，春风软件默认用内置人设与大肥鱼，记忆来源可切回本地记忆；
- **默认关闭**：不启用时 SurfCore 行为完全不变；
- **不传播工具能力**：扩展只有读与写快照，没有把 SurfCore 的插件/技能/消息/工具暴露给春风软件，也没有把春风执行端口暴露给 SurfCore。

## 契约对应

软件侧按 `chunfeng-plan/contracts/persona-provider.md` 的 `persona_source`/`memory_source`/`surfcore` 结构消费快照；`source` 字段应显示为 `builtin`、`surfcore` 或 `local` 之一。快照里没有合法的当前人格/记忆时视为不可用，走兜底。
