# 第三方组件、素材与许可声明

更新日期：2026-12-25

本文件汇总春风·伴侣（Spring）项目中不属于“Spring 原创代码 MIT 许可”的部分。分发本软件时请保留本文件、`LICENSE` 以及随包附带的原始许可文本。

## 1. 项目代码

- **Spring 原创代码与文档**（除本文件列出的第三方组件/素材和上游 SurfCore 补丁外）采用 **MIT License**，见根目录 [`LICENSE`](LICENSE)。版权人写作 “Chunfeng (春风) contributors”。
- MIT 许可不适用于下述第三方组件、字体、立绘和上游 SurfCore 文件。各组件的许可如下。

## 2. 上游 SurfCore 适配文件（随包携带）

发布包中的 `surfcore-carrier/plugins/surfcore/lib/*.js`、`src/bridge.js` 是为了让春风作为 SurfCore 载体运行而准备的修改版文件，来自上游 SurfCore（本包按 SurfCore 0.8.9 修改链整理），并非 Spring 原创代码。SurfCore 的 `package.json` 声明为 **MIT License**；本包已随附上游 MIT 许可原文 `surfcore-carrier/UPSTREAM-LICENSE.txt`（Copyright 2026 Derpyu520 and qq-bridge / QSH contributors），并保留这些文件中的原始版权声明。`plugins/surfcore/extensions/chunfeng-web/` 是 Spring 原创的载体扩展，按 Spring 的 MIT 许可发布。安装器会在修改前备份、校验失败自动回滚；修改版文件与上游原始版本的差异以安装器/扩展说明为准。

## 3. 图片与字体素材

| 文件 | 来源 / 作者 | 许可 | 备注 |
| --- | --- | --- | --- |
| `chunfeng_m5/web/assets/portraits/deepseek-maid.jpg` | 绘师 ZipZipPipe；角色原型：上善无形 / 上善；整理来源：shuaizenge/ai-girls | **CC BY-NC-SA 4.0** | **非商业**；必须署名、注明许可、标明是否修改，并以相同方式共享。原作品：https://www.pixiv.net/artworks/148186519 ；上游 NOTICE：https://github.com/shuaizenge/ai-girls/blob/0e4d101171fa1ee6034288748343346131cff62c/NOTICE.md 。**该图片不在 MIT 许可内。**含此图的发布包整体只能作非商业分发；商业发布必须删除/替换该文件并取得权利人许可。 |
| `chunfeng_m5/web/assets/portraits/{neutral,soft,tsun,concerned}.png` | Spring 项目占位表情（`tools/make_placeholders.py` 生成） | MIT | 项目自制，不含第三方素材。 |
| `chunfeng_m5/web/assets/icon-spring.{svg,ico}`、`icon-spring-{192,256}.png` | Spring 项目构成主义图标 | MIT | 项目自制。 |
| `chunfeng_m5/web/assets/fonts/Orbitron-{500,700}.ttf` | The Orbitron Project Authors | **SIL Open Font License 1.1** | 许可全文：`chunfeng_m5/web/assets/fonts/OFL-Orbitron.txt`；保留字体名 “Orbitron”；未修改。 |
| `chunfeng_m5/web/assets/fonts/ZCOOLQingKeHuangYou-Regular.ttf` | The ZCOOL QingKe HuangYou Project Authors | **SIL Open Font License 1.1** | 许可全文：`chunfeng_m5/web/assets/fonts/OFL-ZCOOLQingKeHuangYou.txt`；未修改。 |

### 音效与语音素材说明

- 公共发布包和 DSH 插件包的构建脚本都排除了 `voices`、`lab` 目录；因此 G2 语音 cue 与实验音频**不随任何对外发布 zip 分发**。源码树/开发副本中的这些音效文件没有附带第三方许可或来源记录，维护者应在再分发前确认其来源与授权，或在发布构建中继续保持排除。
- 用户自行导入的自定义立绘不属于本软件，版权由导入者负责；不要把未获授权的图片塞进发布包。

## 4. 随包 Windows 便携运行时（`surfcore-carrier/.../runtime/`）

发布包在 `surfcore-carrier/plugins/surfcore/extensions/chunfeng-web/runtime/` 内包含固定版本的 Windows x64 便携运行时及 Python 包，便于零 Python 安装使用。完整许可原文位于 `runtime/licenses/`，详细清单亦见 `runtime/THIRD-PARTY-NOTICES.md`；运行时受各自的许可约束，不由 MIT 覆盖。

| 组件 | 版本 | 许可 | 许可文本 |
| --- | --- | --- | --- |
| CPython embeddable（Windows amd64） | 3.12.10 | Python Software Foundation License Version 2 (PSF-2.0) | `runtime/licenses/python-3.12.10.txt` |
| `bleak` | 3.1.0 | MIT | `runtime/licenses/bleak-license.txt` |
| `typing_extensions` | 4.16.0 | PSF-2.0 | `runtime/licenses/typing_extensions-license.txt` |
| `winrt-runtime` | 4.2.1 | MIT | `runtime/licenses/winrt_runtime-license.txt` |
| `winrt-Windows.Devices.Bluetooth`、`Bluetooth.Advertisement`、`Bluetooth.GenericAttributeProfile`、`Enumeration`、`Radios`、`Foundation`、`Foundation.Collections`、`Storage.Streams` | 4!10.0.28000.3231 | MIT | `runtime/licenses/winrt_*.txt` |

- 运行时中仅保留 Windows 蓝牙控制所需后端；未修改许可证与版权声明。
- 固定依赖清单：`runtime/requirements-lock.txt`。

## 5. 外部软件/服务（未随包分发）

以下项目不是本软件的一部分，本包不附带、不重新许可，也不保证其可用性；使用它们需自行安装并遵守其许可/条款：

- DeepSeek Harness / SurfCore：人格、记忆、模型与插件宿主；其许可与隐私规则由上游项目决定。
- Intiface Central / Buttplug：可选的通用设备通路客户端。
- 浏览器（Edge/Chrome 等）及浏览器语音识别服务。
- Tailscale：可选的手机私有网络通路；手机浏览器访问仍由本软件自身做配对/来源校验。
- 各类 AI 模型服务与 API：你选择的模型服务商按其条款处理请求；本软件不替其做隐私承诺。
- Windows 系统组件/Windows 自带运行时（如本机使用 DSH 自带 Python 时）：适用其自身许可。

## 6. 合规提示

- **代码许可（MIT）与内容许可（CC BY-NC-SA 4.0）分开处理**：如果你的使用/分发包含 `deepseek-maid.jpg`，整体分发不得用于商业目的，并须保留作者署名、许可链接与相同方式共享要求。
- 若移除/替换了该立绘，并只使用 MIT 代码、项目自制占位图/图标和 OFL 字体，则代码可按 MIT 分发；OFL 字体和便携运行时的许可仍须保留。
- 本文件不构成法律意见。正式公开或商业发布前，请按你的司法辖区核对署名、非商业限制和上游 SurfCore 许可。
