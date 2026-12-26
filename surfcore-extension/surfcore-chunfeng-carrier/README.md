# SurfCore 第三载体改动包（2026-12-17）

本目录保存了 M5 为把春风接成 SurfCore 第三载体而直接改在本机
`%USERPROFILE%\Apps\SurfCore` 的文件副本，便于迁移到另一台机器或在需要时回滚。

## 覆盖路径

| 本目录文件 | SurfCore 内路径 | 作用 |
|---|---|---|
| `plugins/surfcore/lib/pet-chat.js` | 同名路径 | `/chat` 接受 `carrier=chunfeng`，按结构化输出返回 `reply` 与 `device_intents`；提示词不主动强调 AI/真人身份，仅在明确风险时说明不能承担专业责任 |
| `plugins/surfcore/lib/pet-purpose.js` | 同名路径 | 目的机制接受春风为第三载体 |
| `plugins/surfcore/lib/pet-api.js` | 同名路径 | 本机 `pet-api` 路由支持春风载体 |
| `plugins/surfcore/lib/index.js` | 同名路径 | 插件宿主注入与 carrier 状态聚合 |
| `plugins/surfcore/lib/client.js` | 同名路径 | 插件 UI 的目的载体卡片增加「春风」 |
| `plugins/surfcore/lib/extensions.js` | 同名路径 | 扩展接口的版本契约/加载支持 |
| `plugins/surfcore/lib/memory-card.js` | 同名路径 | 春风载体共享记忆卡支持 |
| `src/bridge.js` | 同名路径 | 主动目的回合的载体占位判断支持 `chunfeng`，避免 QQ 被误触 |

`upstream-backup/` 是修改前的原文件备份。**`plugins/surfcore/lib/client.js` 没有对应的上游备份**（修改前遗漏备份）；如需还原该文件，请使用同版本 SurfCore 安装包重新覆盖。

## transient（春风测试事件用）

`POST /chat` 可带 `"transient": true`。此时 `pet-chat` 不把输入文本追加到该载体的会话历史，也不写入长期记忆，只保留 AI 回复用于下一轮衔接；春风界面的「模拟连接设备 / 模拟停止」走这条路径，避免测试场景台词污染 SurfCore 历史。

## 使用方式

推荐用 `tools/install_surfcore_carrier.py check/install/rollback --surfcore <SurfCore 目录>` 完成备份、覆盖、校验和回滚；它会处理本目录的 7 个 lib 文件、`src/bridge.js` 和 `chunfeng-web` 扩展目录。手工方式：先关闭 SurfCore、备份上述 8 个核心文件，再把本目录 `plugins/`、`src/` 下的对应文件覆盖到目标 SurfCore 同路径并复制 `plugins/surfcore/extensions/chunfeng-web/`；启动 SurfCore 后确认 `~/.dsh/surfcore/pet/host.json` 已更新且 token 可访问 `pet-api`，运行 `node --check`，再启动春风并保持设置 →「SurfCore 宿主」为「自动」。

注意：M5 的自动化测试不依赖本机正在运行的 SurfCore，使用的是临时假 HTTP 宿主；
真实 SurfCore 的端到端对话仍需在 SurfCore 重新启用、host.json 鉴权有效后人工验证。
