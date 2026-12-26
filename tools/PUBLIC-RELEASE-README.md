# 春风·伴侣 0.1.0 对外发布草稿包

这是一个**供继续打包/审查用的草稿包**：代码已包含去个人路径、每用户数据目录、`share` 默认关闭、SurfCore 兼容检查和优雅停机归零等改造；但它尚未完成零代码安装器、代码签名与可信分发的全部工作。

> **设备兼容性免责声明**：本软件目前只对 Mock 演示设备和 DK-PTPRO 蓝牙直连做过验证；Intiface Central（Buttplug）作为通用适配通路保留，但尚未完成真机验证。**不保证兼容市面上的所有情趣设备，也不保证其他品牌/型号可以直接使用。** 如需接入其他设备，需要使用者自行把设备型号、蓝牙特征、控制协议或日志交给 AI/开发者研究适配方案，并自行确认通信协议、电气和使用安全；由此产生的兼容性、设备损坏或安全问题由使用者自行评估和承担。软件里的安全上限只是软件层面的限制，不能替代设备自身保护、说明书要求和自己的判断。

## 本包包含

- `chunfeng-m5/`：春风服务与网页代码（不含数据库、聊天记录、截图、实验音效页面、语音试听素材、tts-lab、桌面壳实验）。
- `surfcore-carrier/plugins/surfcore/extensions/chunfeng-web/`：SurfCore 托管扩展；其中 `runtime/python/` 是随包携带的 Windows x64 便携 Python 3.12.10，以及已装入 `site-packages` 的 `bleak 3.1.0` 和 Windows WinRT 依赖（Mock/网页对话与真实 DK-PTPRO 控制都可用这个运行时）。许可文本在 `runtime/licenses/`。
- `surfcore-carrier/plugins/surfcore/lib/*.js` 与 `surfcore-carrier/src/bridge.js`：春风载体所依赖的 SurfCore 核心文件修改版（基于 SurfCore 0.8.9 修改链）。上游已声明 MIT 许可，原始 MIT 许可全文随包放在 `surfcore-carrier/UPSTREAM-LICENSE.txt`，并保留文件内版权声明。**请先阅读 `surfcore-carrier/PUBLIC-INSTALL.md`，按你的 SurfCore 安装位置合并并备份；不要整包覆盖用户数据目录。**
- `install_surfcore_carrier.py`：SurfCore 补丁的检查/安装/回滚脚本；只改上面 8 个核心文件和 `chunfeng-web` 扩展目录，安装前备份实际变化的文件，校验失败自动回滚。用法见 `surfcore-carrier/PUBLIC-INSTALL.md`。
- `LICENSE`、`PRIVACY.md`、`THIRD-PARTY-NOTICES.md`：正式 MIT 代码许可证、隐私说明与第三方组件/素材许可清单（同样的文件也放在 `chunfeng-m5/` 内便于随源代码分发）。
- `README.md`：本说明。
- `FIRST-RUN-CHECKLIST.md`：第一次使用检查清单（解压、安装、模型/设备/手机/安全/退出与已知边界）。
- `CHANGELOG.md`：0.1.0 公开测试版更新记录（含未完成事项）。

## 未打包/未完成事项（重要）

1. **便携运行时目前仅覆盖 Windows x64**：`runtime/python/python.exe` 是 CPython 3.12.10 embeddable，带 `bleak 3.1.0` 和 WinRT 绑定；在 Windows x64 上扩展会优先使用它，首次启动时暂存到 `dataDir\runtime\python`，不要求系统安装 Python。其他平台仍需系统 Python 3.11+ 并按 `requirements.txt` 安装 `bleak`。运行时许可汇总见 `runtime/THIRD-PARTY-NOTICES.md`。
2. **尚未提供签名安装包**，也没有 Windows Store/MSIX 身份；直接下载 `.bat`/`.zip` 仍可能触发 Windows“未知发布者”提示。零代码、无警告安装需要后续使用可信分发/签名方案，本草稿包不声称已经解决该问题。
3. SurfCore 核心改动已提供带回滚的安装/检查脚本，但仍无自动升级器；目前只验证过 SurfCore 0.8.9 修改链，本包不代表所有 SurfCore 版本通用。
4. **许可与分发边界**：Spring 原创代码采用 **MIT License**（见 `LICENSE`）；但本包保留的 `chunfeng-m5/chunfeng_m5/web/assets/portraits/deepseek-maid.jpg`（ZipZipPipe 绘、上善无形原型）采用 **CC BY-NC-SA 4.0**，**不可商用**，含该图的整包只能作非商业分发，且必须保留署名、许可链接和相同方式共享声明；商业发布必须删除/替换该图片并取得授权。字体为 SIL OFL 1.1，便携运行时的 CPython/bleak/WinRT 等许可见 `THIRD-PARTY-NOTICES.md` 与 `runtime/licenses/`。隐私说明见 `PRIVACY.md`。
5. **音效素材**：正式版界面已移除「陪伴音效（本地声音）」功能与前端播放逻辑，公共发布包与 DSH 插件包也都不包含 `voices/`、`lab/` 音频目录；详见 `THIRD-PARTY-NOTICES.md`。

## 手工试用（草稿）

1. 在解压后的发布包根目录先运行 `python .\install_surfcore_carrier.py check --surfcore "<你的 SurfCore 目录>"`，确认版本和读取状态，再运行 `python .\install_surfcore_carrier.py install --surfcore "<你的 SurfCore 目录>"`（先备份、自动回滚；细节见 `surfcore-carrier/PUBLIC-INSTALL.md`）。如果安装器不适用，再按同一文档手工合并。
2. 把 `chunfeng-m5/` 放到一个可读目录（建议不在只读目录中运行，数据会写用户目录）。
3. 在 SurfCore 扩展配置里填写 `projectDir` 为 `chunfeng-m5` 的绝对路径；`share` 默认不开启；需要手机浏览器访问时再显式设置 `share: true` 并按春风 README 配置 Tailscale。
4. 先在 SurfCore 中启动 `chunfeng-web` 扩展（会优先使用包内 `runtime/python/python.exe`，并暂存到 `dataDir\runtime\python`），或直接双击 `启动春风.bat`（会把包内运行时暂存到 `%LOCALAPPDATA%\Chunfeng\runtime\python`）。命令行方式（实际运行时使用暂存位置；下面以首次双击批处理后的路径为例）：

   ```powershell
   cd chunfeng-m5
   %LOCALAPPDATA%\Chunfeng\runtime\python\python.exe start_chunfeng.py --no-browser
   ```

   默认数据库在 `%LOCALAPPDATA%\Chunfeng\chunfeng.db`（可用 `CHUNFENG_DATA_DIR` 或 `--db` 覆盖）；首次启动会从旧版 `chunfeng-m5/data/chunfeng.db` 复制一次，不删除原文件。
5. 停止/重启托管服务请使用扩展路由或关闭服务；扩展会先调用本机管理接口让设备归零，再结束进程。

## 验证

本草稿发布包不含测试目录；请在源仓库 `chunfeng-m5/` 目录运行下面的验证（截图、数据与实验目录不进入发布包）：

```powershell
python -m unittest discover -s tests
python -m unittest discover -s core_tests
python contracts\tools\check_contracts.py
node tests\web_smoke.mjs
node tests\test_chunfeng_web_extension.mjs
```

本次构建前已验证：Spring 全量 `unittest discover -s tests` 213 项通过，`node tests/web_smoke.mjs` 通过，`node tests/test_chunfeng_web_extension.mjs` 通过；设备扫描错误分类与已连接设备记忆均有对应测试。发布包内的 `FIRST-RUN-CHECKLIST.md` 是给最终用户的手工验收路径。
