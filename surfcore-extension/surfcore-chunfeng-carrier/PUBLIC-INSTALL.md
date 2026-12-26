# SurfCore 春风载体补丁与 chunfeng-web 扩展安装说明（草稿）

本目录是春风对外发布草稿包的一部分。它包含：

- `plugins/surfcore/extensions/chunfeng-web/`：托管启动扩展（启用后启动/守护春风本机服务）。
- `plugins/surfcore/lib/{pet-chat.js,pet-purpose.js,pet-api.js,index.js,client.js,extensions.js,memory-card.js}` 与 `src/bridge.js`：本地修改版 SurfCore 文件。未修改的原文件没有随包分发。

## 要求

- 已安装可运行的 DSH 与 SurfCore，版本与这些文件来源版本一致（本机版本为 SurfCore 0.8.9 修改链）。**不保证可直接覆盖其他 SurfCore 版本**。
- Windows x64 上不需要另外安装 Python：扩展目录自带 `runtime/python/python.exe`（CPython 3.12.10）和 `bleak 3.1.0`/WinRT 依赖，扩展启动时会优先使用包内运行时。第一次启动时扩展会把这份 runtime 暂存到可写的数据目录 `dataDir\runtime\python` 再运行，避免受插件目录权限和长路径影响。只有非 Windows 平台或你手动指定 `python` 时才需要系统 Python 3.11+ 并按 `requirements.txt` 安装依赖。
- SurfCore 插件根目录通常是 `.../SurfCore/plugins/surfcore/`，桥接源码在 `.../SurfCore/src/bridge.js`；请以你自己的安装实际路径为准。

## 自动安装与回滚（推荐）

发布包根目录带有 `install_surfcore_carrier.py`，只处理上面列出的文件以及 `chunfeng-web` 扩展目录，不碰配置、数据库或其他 SurfCore 文件：

```powershell
python .\install_surfcore_carrier.py check   --surfcore "C:\Users\你的用户名\Apps\SurfCore"
python .\install_surfcore_carrier.py install --surfcore "C:\Users\你的用户名\Apps\SurfCore"
python .\install_surfcore_carrier.py rollback   # 默认回滚最近一次安装
python .\install_surfcore_carrier.py list-backups
```

- `check` 只读核对文件哈希、版本和春风载体标记；`install --dry-run` 可先看会改哪些文件。
- 安装前会把**实际发生变化的文件**备份到 `chunfeng-m5\install-backups\surfcore-时间戳\`（可用 `--backup-dir` 改动）；已是最新时不会写文件也不会建备份。
- 安装后校验标记并执行 `node --check`；校验失败会自动回滚。`rollback --backup <目录>` 可回滚指定备份。
- 安装器要求系统有 `node` 才能执行 JS 语法检查（没有时会跳过这一项并提示）；`python` 可用系统 Python 3.11+，也可在首次运行后使用 `chunfeng-m5\data\runtime\python\python.exe`。
- 当前只验证过 SurfCore 0.8.9 修改链；其他版本需人工确认，不要随手加 `--force`。

## 手工合并（先备份！）

1. 先完整备份你的 SurfCore 的 `plugins/surfcore/lib/`、`plugins/surfcore/extensions/`、`src/bridge.js`。
2. 把本目录 `plugins/surfcore/lib/` 下这些文件复制到你的 SurfCore 同路径（覆盖前确认版本对应）；把 `plugins/surfcore/extensions/chunfeng-web/` 复制到 SurfCore 的 `plugins/surfcore/extensions/` 下。
3. 把本目录 `src/bridge.js` 合并到 SurfCore 的 `src/bridge.js`。**不要**用本目录的 `src` 覆盖整个 SurfCore 的 `src`，只替换这个文件并保留你自己的其他文件。
4. 启动/重启 SurfCore，确认扩展接口能看到 `chunfeng-web`；若扩展系统提供 reload，可执行一次重载。
5. 打开 SurfCore 扩展配置，给 `chunfeng-web` 设置：
   - `projectDir`：春风的 `chunfeng-m5` 目录绝对路径（必填；否则扩展会明确报错）。
   - `python`（可选）：Python 可执行文件绝对路径。不填时按 `CHUNFENG_PYTHON` → 包内/staged 的 `runtime/python/python.exe` → DSH 自带 Python → 项目 `.venv` → PATH 中的 `python` 依次查找；包内运行时会先暂存到 `dataDir\runtime\python`。
   - `dataDir`（可选）：数据目录；不填默认 `%LOCALAPPDATA%\Chunfeng`。便携运行时也会暂存到这个目录下的 `runtime\python`。
   - `share`：默认 `false`；需要手机浏览器访问时在春风中按 README 配置 Tailscale，并在扩展配置里显式设 `true`。
   - `allowBuiltinFallback`：默认 `false`。只有在你的 SurfCore 缺少上述春风载体能力、又愿意只用春风内置兜底时，才可显式设 `true`；否则扩展会报错，不会假装 SurfCore 记忆/人格可用。

## 停止/重启边界

扩展启动春风进程时会注入一次性管理令牌并写入 `CHUNFENG_DATA_DIR`；停止、重启和扩展销毁时先请求仅本机可用的 `POST /api/admin/shutdown`，由春风服务把设备归零并关闭设备连接后才结束进程树；拿不到令牌或优雅关闭失败时会保留进程并报错，不直接强杀。

## 许可与隐私

- Spring 原创代码采用 MIT License；发布包根目录的 `LICENSE`、`PRIVACY.md`、`THIRD-PARTY-NOTICES.md` 分别给出完整代码许可、隐私说明和第三方组件/素材清单。
- 本扩展包含的 `runtime/python/` 是 CPython 3.12.10 + bleak 3.1.0 + WinRT 绑定，适用 PSF-2.0/MIT 等各自许可；原文在 `runtime/licenses/`。
- `surfcore-carrier/` 中的 SurfCore 修改版文件属于上游适配补丁，不是 Spring 原创代码，其许可与使用条件请按上游 SurfCore 项目执行。
- 内置的 `deepseek-maid.jpg`（ZipZipPipe 绘、上善无形原型）采用 CC BY-NC-SA 4.0，**不可商用**；含该图的整包只能非商业分发。商业发布请删除/替换该图并取得授权。

## 卸载

- 停用并删除 `plugins/surfcore/extensions/chunfeng-web/`；
- 如果不再需要春风载体，按备份还原被替换的 7 个 `lib` 文件和 `src/bridge.js`（共 8 个核心文件，或运行安装器的 `rollback`）；
- 用户数据在 `%LOCALAPPDATA%\Chunfeng`（其他系统为 `$XDG_DATA_HOME/chunfeng` 或 `~/.local/share/chunfeng`），可按需手动删除；本安装说明不会删除你的数据。
