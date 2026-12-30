# 春风·伴侣（公开测试版 · 网页版）

M5 在 M1–M4 的安全底座、设备守护和界面上接入了**正式人格与记忆来源**：检测到本机 SurfCore 宿主时，春风作为**第三载体**直接调用 SurfCore 的 `pet-api` 完成对话，人格、记忆、目的和模型统一由 SurfCore 提供；未发现 SurfCore 时才退回内置大肥鱼人设、本地轻量记忆与 OpenAI 兼容模型。模型只负责回话与设备意图，输出仍经 `model-output.schema.json` 校验、事件队列和核心安全总督，不能直接控制设备。
当前测试形态是**本机服务 + 浏览器界面**，不提供桌面 exe 封装；桌面上的“春风”快捷方式只是一个指向 `启动春风.bat` 的 `.lnk`，用于一键启动并打开浏览器，关闭启动窗口即停止服务。最终桌面外壳留到后续阶段。手机原生端、云同步、排行榜继续留到后续；屏幕/视频共看已接入实验性 M5.5（本地优先、默认不主动截屏）。设备通路仍包含 **Intiface Central（Buttplug）通用适配**、**DK-PTPRO 蓝牙直连**和 **Mock 开发演示**三种后端，并支持从 `custom_adapters/` 加载自定义适配器（见 `ADAPTER-GUIDE.md`）；另有主题配色自定义和语音转文字。

> 18+ 边界：主界面首次打开有年龄确认，**后端同样要求先完成年龄确认**：未确认前拒绝开始会话、发消息、恢复和手动控制（停止请求始终可用）。该确认只是用户自我声明，本地软件无法核验身份证件或真实年龄。内置固定规则要求不涉及未成年人/非自愿/违法内容，成人向内容本身不在拦截范围。

> 许可提醒：代码采用 **MIT**；内置 `deepseek-maid.jpg` 立绘为 **CC BY-NC-SA 4.0**，含该图的整包**不得商用**，商业发布前必须移除或取得授权。完整第三方清单见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

> 提示词边界：春风载体（以及 SurfCore 通用聊天提示）不再主动强调 AI/真人身份；只在涉及明确的医疗、法律、财务、心理、人身安全等风险时，说明不能承担专业责任并建议寻求专业帮助或自行核实。对话语气按亲密、双向、自然的相处写，不写成服务流程、命令面板或系统播报；机器状态会翻译成人话再给模型，停止后先安抚、不催促。回复正文不报设备强度、时长、百分比、上限等数字，设备参数只放在结构化 `device_intents` 里由后台校验执行；句长、语气词与括号动作按当下情境和节奏自然决定，不再强制每条带括号动作或固定“先顶后软”的话术；SurfCore 语音对话不加括号动作，避免被 TTS 念出。提示词还写明彼此照看的责任：不硬撑、不逞强、不利用依赖/愧疚/占有欲控制对方；不做无法担保的事，不承诺或担保法律、医疗、心理、安全结果，不用“保证没事”“绝对安全”替代专业判断。

> **设备兼容性免责声明**：本软件目前只对 Mock 演示设备和 DK-PTPRO 蓝牙直连做过验证；Intiface Central（Buttplug）作为通用适配通路保留，但尚未完成真机验证。**不保证兼容市面上的所有情趣设备，也不保证其他品牌/型号可以直接使用。** 如需接入其他设备，需要使用者自行把设备型号、蓝牙特征、控制协议或日志交给 AI/开发者研究适配方案，并自行确认通信协议、电气和使用安全；由此产生的兼容性、设备损坏或安全问题由使用者自行评估和承担。软件里的安全上限只是软件层面的限制，不能替代设备自身保护、说明书要求和自己的判断。

## 许可证、隐私与第三方声明

- **代码**：Spring 原创代码与文档采用 [MIT License](LICENSE)（Copyright (c) 2026 Chunfeng (春风) contributors）。上游 SurfCore/DeepSeek Harness 的适配补丁文件不属于 Spring 原创代码，受其各自许可约束。
- **第三方组件与素材**：完整清单见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。内置的 `deepseek-maid.jpg` 立绘由 ZipZipPipe 绘制、上善无形原型，采用 **CC BY-NC-SA 4.0**（署名、非商业、相同方式共享），**不在 MIT 许可内**；含该图的整包只能作非商业分发，商业发布前必须删除/替换并取得授权。字体为 SIL OFL 1.1；Windows 便携运行时内含 CPython 3.12.10（PSF-2.0）、bleak 3.1.0（MIT）和 WinRT 绑定（MIT），许可原文随包放在 `runtime/licenses/`。
- **隐私**：见 [PRIVACY.md](PRIVACY.md)。本软件无官方账号/云端/遥测；聊天、记忆、设备事件默认保存在本机数据目录，只有你配置的 AI 模型、开启的屏幕共看/浏览器语音转文字/手机访问等场景会按说明联网。

## 运行

基础运行只依赖 Python 3.11+ 标准库；使用 DK-PTPRO 蓝牙直连需要 `bleak`。Windows 公共发布包已内置便携 Python 3.12.10 与 bleak/WinRT 依赖，无需另装 Python。便携运行时是从本机环境整理的第三方二进制集合，**没有代码签名，也未提供可复现构建**；包的 SHA256 只用于校验文件完整性，不证明构建来源。对来源有更高要求时，请使用官方 CPython 安装与 `runtime/requirements-lock.txt` 自行安装依赖。

### 一键启动（正式使用推荐）

双击目录里的 **`启动春风.bat`**（或在该目录执行 `python start_chunfeng.py`）。它会：

- 自动查找本机 Python 3.11+（`.venv`、`py -3`、`python`），缺 Python、缺文件、端口被占时给出中文提示；
- 启动本地服务并打开浏览器，只监听 `127.0.0.1`，不启用托盘/全局热键；
- 如果春风已经在运行，直接复用并打开页面，不会再起第二个服务；
- 首次进入未确认 18+ 时，后端仍会拒绝开始、聊天和手动控制，只有停止请求可用；
- 关闭这个窗口或按 `Ctrl+C` 会停止服务，并把设备输出归零。

`python start_chunfeng.py --clean-test-settings` 可在启动前关闭数据库里保存的测试开关（开发管理员模式、屏幕共看、云端同意），**不动聊天记录、模型配置和 API Key**。常用参数：`--port 8766`、`--db <数据库路径>`、`--device mock|intiface|dk-ptpro`、`--no-browser`。

> 正式默认值：年龄未确认、`dev_mode=false`、`screen.enabled=false`、`screen.cloud_consent=false`，核心生效上限 `20 / 3000ms / 700ms / 2000ms`；`session_cap_ms` 默认 `1200000`（20 分钟），按**设备连续活跃使用时长**累计，达到上限自动停机并进入 `stopped`，需手动恢复后才能重新开始；聊天/待机（设备输出为 0）不计时，空闲 2 分钟累计时长归零。`cooldown_ms` 仅作协议兼容字段（默认 `0`，不生效）。之前的测试数据库可能还保留旧测试开关；启动器发现后会给出提醒和清理命令。

### 桌面快捷方式（发布给他人时）

双击根目录里的 **`安装桌面快捷方式.bat`**，会在当前用户的桌面生成 **`春风.lnk`**，目标指向同目录的 `启动春风.bat`，工作目录自动设为项目目录。之后双击桌面上的“春风”即可启动服务并打开浏览器；首次仍会看到年龄确认。如果本机没有 Python 3.11+，启动窗口会保留并显示中文提示。快捷方式不写注册表或系统目录，不需要时直接删除桌面图标即可。该流程不需要也不依赖 `exe`。

如果要用原来的完整入口（托盘、更多参数）启动：

```powershell
cd chunfeng-m5
python -m chunfeng_m5
```

默认行为：起 `http://127.0.0.1:8765`，打开浏览器，启用托盘图标（停止只使用页面按钮）。数据库默认在用户数据目录：Windows 为 `%LOCALAPPDATA%\Chunfeng\chunfeng.db`，其他系统为 `$XDG_DATA_HOME/chunfeng` 或 `~/.local/share/chunfeng`；旧版的 `chunfeng-m5/data/chunfeng.db` 会在首次启动时**复制**过去（不删除原文件），之后不再自动覆盖。可用环境变量 `CHUNFENG_DATA_DIR` 改到便携目录，或传 `--db`。

常用参数：

```powershell
python -m chunfeng_m5 --port 8765 --no-browser
python -m chunfeng_m5 --no-tray --no-browser   # 无桌面/只跑服务
python -m chunfeng_m5 --no-mock                            # 不启用内置 Mock
python -m chunfeng_m5 --device intiface                    # 用 Intiface Central（需先手动启动它）
python -m chunfeng_m5 --device dk-ptpro                    # DK-PTPRO 本机蓝牙直连（需 pip install bleak）
python -m chunfeng_m5 --device mock                        # 强制 Mock
python -m chunfeng_m5 --db <数据库路径>
```

本目录是自包含整包：进入解压后的 `chunfeng-m5/` 即可运行，核心在随包的 `chunfeng_core/`，设备守护在 `chunfeng_device/`，契约与向量在 `contracts/`。`python -m chunfeng_m5 --help` 可看完整参数；默认只监听 `127.0.0.1`，只有显式加 `--share`（见下节）才监听 Tailscale 访问所需的 `0.0.0.0`。

### 手机浏览器访问（Tailscale，可选）

不装 App、不暴露给校园网其他设备，用手机浏览器连电脑上的春风：

1. 电脑和手机都安装并登录同一个 Tailscale 账号；手机连任意网络即可，电脑在校园网下也能通过 Tailscale 连出。
2. 电脑上执行 `python start_chunfeng.py --share`（或 `python -m chunfeng_m5 --no-tray --no-browser --share`）。默认不加 `--share` 时服务仍只监听 `127.0.0.1`，不会开放手机访问。
3. 电脑端「设置」→「手机访问（Tailscale）」会显示手机地址（形如 `http://100.x.x.x:8765/`）和 8 位配对码（形如 `ABCD-EFGH`）；服务窗口也会打印同样信息。
4. 手机浏览器打开该地址，首次进入是配对页：输入电脑上显示的配对码。配对成功后手机会记住一个 HttpOnly、SameSite=Strict 的 Cookie（有效期 **30 天**），之后重新打开无需再配对；可正常聊天、查看状态和控制电脑已连接的设备。屏幕共看仍建议在电脑端操作：画面捕获依赖浏览器 `getDisplayMedia`，手机浏览器支持有限。
5. 安全边界：分享模式下只接受**本机回环**与 **Tailscale 私有地址**（`100.64.0.0/10`、`fd7a:115c:a1e0::/48`）来源，校园网/局域网其他设备直接返回 403；Host/Origin 也做校验。手机端在未配对时只能拿到静态页面和配对接口，API 与 WebSocket 全部返回 401。
6. 想换配对码或让已配对手机立即失效：电脑端「设置 → 手机访问（Tailscale）」点「重置配对」，会换新配对码和新的访问令牌，旧手机的 Cookie 立即失效。也可以在停止服务后删除用户数据目录下的 `share-auth.json`，再以 `--share` 重启。
7. 已知限制：手机浏览器版依赖电脑端服务一直开着；Tailscale 在双方无法打洞时会走中继；手机暂时没有原生通知/后台保活能力，电脑锁屏或服务关闭后手机也会断开。**Android 独立 APK（不依赖电脑）仍留到后续里程碑**（见 `ROADMAP.md` 第 4 节）。手机浏览器版在 390×844 视口实测通过，电脑端 1440×1000 布局不变。

### 视频节奏（M7 首版，本地运动量快层）

主界面「更多 → 视频节奏」里选择一个本地视频文件即可开始试：画面只在浏览器本地降采样分析，不上传视频、不调用云端视觉模型，也不抓声音。播放后约每 0.8 秒计算一次画面帧差运动量，平滑映射成设备强度并更新画面阶段（轻缓 / 起伏 / 加快 / 急促）。

边界与交互：

1. **只有设备已连接且控制者是 AI** 时才会把节奏转成设备意图；停止状态、手动接管、未连接或未 AI 控制时只显示“分析中/未驱动”，不会抢控制权。切到手动控制后节奏自动失效。
2. 强度仍受当前安全上限（默认 20）、700ms 最小间隔和看门狗约束；不会超过“开始 AI”之外的权限。
3. **暂停视频、结束视频或关闭面板只会停止更新节奏，不会把设备归零**。设备保持最后一次 AI 节奏强度；要停设备仍只按右下角红色「停止」按钮（设备掉线/看门狗仍照旧归零）。
4. 首版只做“运动量→强度”的本地快层，不做镜头/动作语义识别、不接视频音频，也不写入聊天记录；屏幕共看（M5.5）仍是另一条独立能力。

### 真实设备怎么接（M4）

1. **Intiface Central（推荐通用路径）**：安装并手动启动 Intiface Central，确认它监听 `ws://127.0.0.1:12345`；本软件**不会自动安装或拉起它**。启动本软件后进入「设置 → 设备接入」，后端选 Intiface Central，点「扫描设备」，从列表里连接一台支持的设备（需设备在 Intiface 的设备列表中）。未启动时扫描会返回明确的引导错误。
2. **DK-PTPRO 直连**：在本机 Python 环境执行 `pip install bleak`，打开系统蓝牙；设备型号 DK-PTPRO，需在开机后 5 分钟广播窗口内，且没有被手机或其他程序占用。后端选 DK-PTPRO 后扫描并连接；该型号只支持 `vibration` / `suction`。
3. **Mock**：只用于本机界面与流程演示，不访问任何真实硬件。

真机链路（Intiface/DK-PTPRO）的协议适配层已用可注入的假传输层测试；**DK-PTPRO 真实连接、手动震动/吮吸、停止归零与恢复，以及真实模型驱动 DK-PTPRO 持续输出与停止已于 2026-12-19 在本机实测通过；2026-12-23 深夜在当前版本再次完成连接 → AI 驱动输出 → 手动接管 → 停止归零 → 停止后继续聊天 → 断开重连全流程复查**。振动前必须先用设备实体键切到震动模式（见下方手动控制说明）；2026-12-23 切换模式后，手动强度 10、1200ms 由用户确认有体感，软件回读为 `vibration=10 → 0`。Intiface 真机链路仍待补测。接入硬件前可先运行 `python tools\device_probe.py` 检查 Intiface 端口与 DK-PTPRO 蓝牙广播。真实设备安全上限（20/3000ms/700ms/2000ms）仍是暂定值；运行时不进入冷却（`cooldown_ms` 仅保留作旧数据兼容字段）。

设备失联（DK-PTPRO 心跳写入失败、Intiface 设备被移除、命令写入失败）会由适配器明确标记，守护随即上报 `device.state{connected:false}`，核心按 `device_lost` 停止并归零显示；停止/到期归零失败也不再伪装成功，而是报 `internal_error`、断开逻辑设备并进入 `connected:false`，避免“界面显示已停、硬件仍输出”的假安全态。

### 第一次进入

1. 通过 18+ 年龄确认（这是用户自我声明的知情确认，不是身份证/人脸等真实年龄核验；未确认时后端会拒绝聊天、开始和手动控制，只有停止可用）。
2. 右侧「设备抽屉」里选择 **开始（AI）** 或 **开始（手动）**；设备连上后，抽屉的「手动控制」可以直接选模式（震动/吮吸等）、拖强度并点「发送到设备」，必要时会自动开始或接管手动控制。**DK-PTPRO 使用振动前，先短按机身震动实体键（X 形按键区左下角锯齿波纹图标，即说明书中的 C 键）切到震动模式；长按 2 秒停止。这个模式切换只能靠实体键，软件不能替你切。** 震动会持续运行（页面约每 2 秒续一次信号），直到把强度调回 0 再发送或按右下角停止；吮吸是单次动作。停止仍然只认右下角按钮。模型也能感知设备当前支持的模式、安全上限、输出、控制权和真实的手动操作事件，并通过 `device_intents` 提出调整意图（由后台校验执行）。
3. 在对话区说话；Mock 设备会按占位 Brain 返回的意图动起来，抽屉里能看到通道、强度、上限与会话计时。
4. 任何状态都可以点右下角 **停止** 立刻停下设备；这是唯一的停止入口。聊天文本、语音、模型回复、超时和页面断开都不会触发停止。停止不清空对话、不结束聊天，但恢复必须手动。
5. 顶部「调试台」可看状态快照、设备、会话事件、审计日志、原始 WS 事件，并可模拟设备掉线/重连；设备掉线和看门狗只做硬件归零保护，不是聊天或模型可触发的停止方式。
6. 顶部「设置」→「外观」可切换 4 套主题或自定义主色/背景/文字；停止按钮与安全警告色固定为红色，对比度不足的组合会被拒绝并提示。主题保存在本机 SQLite。
7. 输入框右侧「按住说」：按住讲话、松开结束，识别结果只填入输入框，需要确认后再点发送；识别由浏览器提供，音频可能发送至浏览器厂商，本软件不保存录音。语音识别结果同样只是普通聊天内容，不触发停止；即时停止只使用页面按钮；浏览器不支持时按钮会禁用并提示换用 Edge/Chrome。

**连续对话（「连续对话」按钮）**：点一次进入连续对话，之后每说完一句会自动发送，不需要逐句点发送；AI 回复以文字逐字流式显示（约 68ms/有效字，相当于原 85ms/字再提速 1.25 倍；标点、换行、空格和符号不单独占节拍、不额外停顿，紧跟在相邻文字后最快带出）。**AI 正在回复时，只要语音识别检测到用户开口就立即硬打断**，停止当前流式输出并丢弃剩余内容；下一轮会明确告诉 AI 上一条回复被用户强行打断（内置模型与 SurfCore 路径都适用）。不做软打断、不分析打断原因，也不发送语音回复；再次点「结束连续对话」或页面离线即退出。连续对话模式只改变语音输入和回复显示方式，不改变聊天安全边界。
8. 「设置 → 设备接入」可切换设备后端、扫描设备、连接/断开当前设备；切换后端时若正在运行，会先按 `system` 停止并归零。
9. **沉默续句**：在「开始（AI）」会话中（`active` / `connected` / `stopped`；旧版本遗留的 `cooldown` 状态仅作兼容），如果用户 25 秒没有继续说话、距上一次主动续句至少 90 秒，模型可以主动接一句；每个会话最多 3 次。用户一发新消息就取消旧计时，关闭或切到 SurfCore 模式会取消；按停止不会取消，续句只陪他说话，不允许带设备意图，停止期间也不会碰设备，空回复就不显示，失败也不会把聊天界面刷满错误。这是临时小机制，正式人格的主动表达后续再替换。
10. **对话阶段**：右侧设备抽屉「会话」区显示「此刻阶段」，只取五个定性阶段之一：初起 / 靠近 / 升温 / 沉浸 / 回落，不显示评分或进度条。阶段由模型在结构化输出里可选给出（固定提示词有说明），经协议校验后持久化到本机设置并随状态快照更新；模型不给或给非法值就保持上一阶段，不影响对话和设备控制。
11. **记忆面板**：顶部「记忆」打开独立面板，显示当前记忆来源（SurfCore 统一提供 / 本地记忆 / 无）与 SurfCore 状态。SurfCore 可用时面板会提示长期记忆由 SurfCore 统一提供、春风只读，并提供主界面链接，不再在这里误改；内置/本地模式可单独保存默认记忆卡，也能逐条新增、编辑（类型+文本）和删除本地记忆。记忆内容按下一轮对话生效，不会绕过模型前的内容守卫。
12. **清空当前对话（仅测试阶段）**：顶部「设置 → 测试阶段」提供「清空当前对话」按钮，二次确认后删除本机全部用户与 AI 消息，并清空 SurfCore 中 `chunfeng` 载体的当前会话历史（`POST /history/clear`）；不会删除 SurfCore 记忆卡、人格、长期记忆、本地记忆条目、模型设置或设备状态。下一轮对话仍会带上 SurfCore 原有的长期记忆，但不会恢复已清空的当前对话上下文。这个按钮只用于当前测试阶段，正式版会移除或替换。
13. **多会话分支**：主界面左侧可展开/收起的会话栏支持「新会话」、切换、重命名（最多 30 字）和删除；各会话在本机 SQLite 中按 `conversation_id` 隔离消息与标题，并向 SurfCore 传各自独立的 `sessionId`（对应 `pet-chat.js` 的分支历史文件），共享同一张人格/长期记忆卡；删除或清空当前分支不会影响其它分支、记忆卡和设备状态。设备连接、输出与停止按钮是全局的，不随会话切换而改变；旧版已有单条会话数据保留为默认分支，新建分支自动分配独立 `session_key`。
14. **设备连接方式（手动）**：默认不再后台自动扫描蓝牙。需要连接设备时，在「设备控制」里点「扫描设备」；扫描一次只在你点击时发生。也可以从「已连接的设备」列表里直接点「连接」，不必重新扫描。服务启动、打开网页或刷新页面都不会主动发起 BLE 扫描。真实设备首次连接成功后仍会触发一次模型主动感知，但不会自动开始会话或输出；Mock 连接不触发。
15. **SurfCore 插件托管启动（chunfeng-web 扩展）**：`surfcore-extension/surfcore-chunfeng-carrier/plugins/surfcore/extensions/chunfeng-web/` 是本版新增的 SurfCore 扩展。它只负责本机春风服务的托管：扩展启用后每 15 秒检查一次 `http://127.0.0.1:8765/api/state`，不健康就自动拉起 `python -m chunfeng_m5 --port <port> --no-browser --no-tray [--share]`，服务挂掉后按退避重试。路由挂在 `/dsh-surfcore/ext/chunfeng-web/`：`GET /status`、`POST /start`、`POST /stop`、`POST /restart`。如果 8765 上已有手动启动的服务，扩展会复用而不抢占，`/stop` 也只会停止它自己启动的进程。**对外发布版默认 `share=false`**；需要在扩展配置里显式把 `share` 设为 `true` 才开放手机访问。扩展必须显式配置 `projectDir`（或设置环境变量 `CHUNFENG_HOME`）指向春风项目根目录，并把 Python 配置为 `python` 字段或 `CHUNFENG_PYTHON`；会依次优先用配置路径、项目 `.venv`、`%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe` 和 PATH 上的 `python`，不再写死本机 Python 路径。启动子进程时扩展设置 `CHUNFENG_DATA_DIR` 指向每用户数据目录（可用 `dataDir` 配置覆盖），并注管理令牌；停止或重启时先调用仅本机可用的 `POST /api/admin/shutdown`（带 `X-Chunfeng-Admin-Token`），该接口会先执行 `app.shutdown()` 让设备归零再返回，之后扩展才等待进程退出/在确认归零后兜底结束进程树，避免直接 `taskkill` 导致设备保持输出。`onDispose` 也只在优雅归零确认成功后才同步清理。请求 `/start` 前会检查 SurfCore 是否安装了春风载体兼容补丁（`pet-chat` 的 carrier/voice_cue/sessionId 与 `pet-api` 的 screen/chat、history/clear）；缺少时明确报错，除非显式配置 `allowBuiltinFallback=true`。它不改变人格、记忆或对话，也不替代 Tailscale 配对；想要关闭可在 SurfCore 扩展状态停用 `chunfeng-web` 或把 `autoStart` 设为 false。
16. **SurfCore 宿主版本契约与明确降级**：春风读取 `host.json` 时校验 `version=1` 与 `pluginVersion`（要求 `0.8.9`–`0.8.x`，至少 `0.8.9`）。字段缺失、插件过旧、或版本超出已验证范围时：选择“只用 SurfCore”会在设置页和模型回合明确报错；自动模式会带原因降级到内置模式，不会静默假装可用。这样 SurfCore 升级或接口变动时能明确发现问题，而不是让春风半死不活。
17. **配置入口统一**：SurfCore 可用时，“设置 → 人格与模型”里的可编辑来源/模型/API Key/内置人格卡控件会隐藏，只保留只读的人设、记忆、Brain 来源状态和“由 SurfCore 统一管理”的提示；要改人格/记忆/模型请去 SurfCore 的设置/角色管理。只有在“仅内置”模式或 SurfCore 不可用降级时，才显示这些本地兜底配置。设备、屏幕共看、手机访问、外观等仍是春风的本地配置，继续留在本页。
18. **构成主义应用图标**：顶部品牌、配对页、年龄确认页、浏览器 favicon 和桌面 `春风.lnk` 快捷方式统一使用构成主义风格图标（米白底、红色圆日、一道黑色斜向风带，不含文字）。矢量源为 `chunfeng_m5/web/assets/icon-spring.svg`，同时提供 `icon-spring.ico`（多尺寸）与 `icon-spring-192.png` / `icon-spring-256.png`；桌面快捷方式脚本会写入该 `.ico`。
19. **首启引导与状态提示**：首次确认年龄后弹出一次性「第一次使用？先看这三件事」引导（连接设备、认识角色、随时停下与安全上限），之后可从顶部「更多 → 使用引导」再次打开。主界面持续显示设备连接状态、当前安全上限（强度/单条/最小间隔）与最近停止原因；设备未连接、模型未配置或已连接未启动时显示带下一步按钮的就绪横幅，点击相应按钮可直接打开设备控制或设置。停止入口与安全上限仍由原有的后端/前端硬约束决定，这些提示只做引导，不改变安全逻辑。引导看完后（确认或关闭）将不再自动弹出。
20. **设备扫描与故障排查**：设备抽屉会保留最近一次扫描/连接失败或自动重连失败的原因，并把常见问题翻成可执行的下一步：蓝牙权限被拒绝、系统蓝牙未开启、适配器被其他程序占用、设备不在广播窗口或连接失败等。扫描完成后，抽屉内会列出本次发现的设备，可直接点「连接」；没有发现 DK-PTPRO 时会提示先确认设备已开机、没被手机占用、短按震动键切模式，并在 5 分钟广播窗口内重试。该提示只是界面引导，不改变安全上限，也不会绕过自动重连退避。
21. **AI 控制灵敏度**：「设置 → 安全上限」里的滑块可把 AI 对话设备意图的档位按百分比缩放（50%–200%，默认 100%），改完立即保存。灵敏度只作用于大模型对话产生的 `device_intents`：100% 为标准；低于 100% 更保守；高于 100% 更容易达到较高档位。换算结果仍会被当前强度上限和协议范围截断，模型会收到当前灵敏度提示；手动控制、停止、设备失联/看门狗保护和视频节奏不受这项设置影响。
22. **手动把当前分支载入长期记忆**：设置 →「开发管理员模式」里新增「把当前分支整条对话载入记忆卡」按钮（开发管理员模式可保持开启）。确认后会读取当前会话分支的整条对话（用户与 AI 消息，跳过系统提示与空消息，保留原始时间戳），经 SurfCore 的 `POST /memory/import` 显式写入记忆卡并执行一次记忆维护；只处理当前分支，不影响其他分支，也不改动开发管理员模式/自动记忆开关、设备或当前会话上下文。需要 SurfCore 0.8.9 且已安装带 `/memory/import` 的春风 carrier 补丁（旧 carrier 会明确提示 404/未兼容）。已导入的内容由 SurfCore 侧按原始日期+发送者+文本去重。
23. **导出当前对话**：主界面左侧会话栏底部提供「导出 TXT / 导出 JSON」按钮，将当前分支的全部消息（角色、正文、时间）导出为本地文件；只读导出，不请求模型、不修改数据库、对话记录和记忆，不影响其他会话或设备状态。接口为 `GET /api/conversation/export?format=txt|json&conversation_id=...`，沿用本机/Tailscale 配对鉴权，以附件下载返回。

运行时不再进入冷却：新会话不会写入 `cooldown`，手动恢复（`session.resume`）直接回到 `connected`，仍需手动开始新会话；`cooldown_ms` 仅作协议兼容字段（默认 0，不生效）。停止只暂停设备上的输出，不是对话结束：可以继续聊天、接话、聊别的或安静待着，本地模式也能继续沉默续句，但不会有设备意图，AI 不会因此沉默或把对话收掉，也不会输出任何停止字段。关闭/刷新页面或最后一个页面断开不会停止设备。设备连续活跃使用达到 `session_cap_ms`（默认 20 分钟）会由底层状态机自动停机，界面显示“已运行 mm:ss / 20:00”，停止后同样需手动恢复，AI 也不能自行续上。

### 人格、记忆与模型（M5）

- **人格与记忆来源（SurfCore 第三载体）**：设置 →「人格与模型」可选「自动（发现 SurfCore 就用）」「只用 SurfCore（缺失直接报错，不静默切换）」「仅内置人格 + 本地记忆」。自动模式下，春风读取 SurfCore 写出的 `host.json`（默认 `~/.dsh/surfcore/pet/host.json`），用其中的地址、API 前缀和 token 访问本机 `pet-api`；人设、记忆、目的状态和模型都由 SurfCore 统一管理，春风不再自己拼一套人格/记忆主路径。宿主存在但鉴权失败或不就绪时，设置页明确显示“已发现宿主但不可用”，不会假装在线；此时自动模式**不会**悄悄退回内置，需要重启/恢复 SurfCore，或手动切到「仅内置」。
- **SurfCore 侧改动**：SurfCore（通常安装在 `%USERPROFILE%\Apps\SurfCore`）需合并本包附带的改版核心文件（见 `surfcore-extension/surfcore-chunfeng-carrier/PUBLIC-INSTALL.md`）。安装脚本会先备份再替换，校验失败会自动回滚；**安装前建议另行备份整个 SurfCore 安装目录**，也可在需要时运行 `python install_surfcore_carrier.py list-backups` / `rollback --backup <备份目录>` 手动恢复。改动把 `chunfeng` 正式加入 `pet-chat`、`pet-purpose`、`pet-api`、`bridge` 与插件 UI/客户端；`/chat` 支持 `carrier: "chunfeng"` 与 `structured: true`，返回 `reply` 与结构化 `device_intents`，目的系统把春风当作 QQ、桌宠之外的第三个载体并继续遵守单执行者规则。春风还会后台长轮询 `/events?carrier=chunfeng`，把 SurfCore 目的机制产生的 `proactive` 主动搭话写入当前对话并广播到界面；要收到主动搭话，需在 SurfCore 设置里把「主动搭话载体 / 目的载体」选为「春风」（若当前设为其它载体则不会产生真实主动消息）。
- **内置兜底与本地轻量记忆**：仅内置模式下默认使用大肥鱼人设卡（默认比用户年长、成熟有主见、嘴硬心软；关心自然说、不训话、不居高临下；傲娇只用于调情和掩饰在意，不冷落人；不设定具体年龄和性别；不强调技术身份，只在明确风险时提示不能承担专业责任）和本地记忆（偏好 / 约定 / 边界 / 其他，单条 ≤500 字，最多 200 条，SQLite 保存）。设置 →「人格与模型」下可编辑内置名字（≤24 字）与人格卡（≤8000 字，支持 `{{name}}` 占位符）；顶部独立「记忆」面板负责默认记忆卡（≤4000 字，与本地记忆条目合并后总长截到 2400 字）与记忆条目的新增/编辑/删除。人格和记忆各有独立恢复默认入口。这些自定义只影响内置模式或内置兜底，**不会覆盖 SurfCore 可用时的当前角色人设与记忆卡**。
- **OpenAI 兼容模型**：仅在未走 SurfCore 时生效；设置 →「服务商预设」可下拉选择 DeepSeek / OpenAI / 通义千问 / 硅基流动 / OpenRouter / Ollama / LM Studio，或选「自定义」；API 地址与模型也提供下拉预设，并可切到自定义输入。软件只连接你填写的地址（自动补 `/v1/chat/completions` 或 `/chat/completions`）。**API Key 使用当前 Windows 账户的 DPAPI 加密后保存在本机 SQLite**（`model.api_key_enc`）；设置接口与调试接口只返回 `model.api_key_set` 布尔值，不回传明文 Key；旧版明文 `model.api_key` 在应用启动时自动迁移为密文并删除明文；设置页 Key 留空表示保持原 Key，另有「清除已保存的 Key」按钮。DPAPI 密文绑定当前 Windows 账户与本机，换账户/换机无法解密需重填。Base URL 为兼容本机模型允许 `http://` 与 `https://`，连接远端地址请自行使用 HTTPS；未启用或缺配置时回退内置占位 Brain。模型没有直接设备命令能力，只能产出 `device_intents`。
- **沉默续句与上下文摘要**：`ModelBrain` 请求会把最近 20 条完整历史之前的对话压成 `history_digest`（每行最多 120 字、带说话人标签），并支持 `followup` 类型的空用户回合；续句提示要求自然、不重复、不催促，续句不产生设备意图。SurfCore 模式下不调度这套续句，由 SurfCore 自己的目的机制负责主动表达，避免两个大脑同时开口。
- **设备事件存储与回看**：`device_events` 表按事件记录真实设备与 Mock 的连接/断开/开始/停止；`_sync_device_event_log_locked` 负责真实/Mock 状态迁移落库（来源区分 `mock` / `intiface` / `dk-ptpro`）。最近 12 条事件会进入 `_build_turn_request`；内置 `ModelBrain` 用自然中文背景块，SurfCore 通过 `/chat` 的 `deviceEvents` 参数在春风载体提示词里追加最近经过。事件只是背景，不是控制指令，也不改变停止/安全边界。
- **内容守卫**：用户消息在调用模型前经过确定性检查；涉及未成年人关键词/低于 18 岁的年龄表达直接拒绝，不调用模型、不产生设备意图。它是**最窄的兜底，不是内容审核系统**：只检查用户输入，不审核模型输出；中文数字（如「十七岁」）、拆字、繁体/变体、拼音等可能绕过，不能替代模型自身安全能力与人工审核。用户原文在检查前已写入本地历史。模型输出仍经固定规则、Schema 与核心安全层三重兜底。成人向内容本身允许（仅成年人、自愿、合法），三条红线是不可覆盖的固定规则。
- **对话阶段**：`model-output` 增加可选 `stage`（初起/靠近/升温/沉浸/回落），人设卡与提示词只作定性引导，不用数值打分；春风内置模型与 SurfCore 载体都透传 stage，`app.py` 校验后更新并随 `state.snapshot` 广播，界面只展示当前标签。
- **记忆与隐私**：本地记忆/模型配置只保存在本机 SQLite；SurfCore 快照是本机文件。没有把 SurfCore 的设备、工具、消息或技能能力暴露给模型，也没有把春风执行端口暴露给 SurfCore。模型 API Key 以 DPAPI 密文存储，接口只回 `model.api_key_set`；调用模型时密文在内存中解密为请求头使用，不写日志。

`stopped` 的原停止原因/时刻会写入 SQLite（`settings.runtime.session`），**重启后仍保持停止，不能靠重启绕过**；旧版本遗留的 `cooldown` 记录只做兼容读取。正常关闭时若仍在 `active` 先按 `system` 停止并归零；异常退出的遗留 `active` 启动时也补一次 `system` 停止和审计。

## 结构

```
chunfeng-m5/
├─ chunfeng_m5/
│  ├─ app.py        装配：SessionMachine + EventQueue + SQLite + Brain 线程 + WS 广播
│  ├─ diagnostics.py  脱敏设备诊断导出（隐藏地址/用户路径/账号/长数字）
│  ├─ device_client.py  核心到设备守护子进程的 stdio JSON Lines 桥（请求/事件/心跳）
│  ├─ store.py      线程安全 SQLite，单事务记录状态转移/会话事件/审计
│  ├─ brain.py      BrainProvider 协议 + 离线占位 Brain + OpenAI 兼容 ModelBrain
│  ├─ persona.py    内置大肥鱼人设 + SurfCore 快照读取/回退 + 本地记忆块
│  ├─ guard.py      模型前确定性内容守卫
│  ├─ server.py     标准库 HTTP + 手写 WebSocket，静态界面与本地 API
│  ├─ desktop.py    Windows 托盘（ctypes；全局热键已停用）
│  ├─ main.py       入口、参数、生命周期
│  ├─ web/          全屏 galgame 界面、调试台、设置、18+ 门
│  ├─ web/js/       前端拆分模块（device-tools.js：后端渲染与脱敏诊断导出）
│  └─ web/assets/portraits/  4 张表情占位素材 + 1 张内置原图（deepseek-maid.jpg）
├─ chunfeng_device/ 设备守护与适配器（Intiface、DK-PTPRO、Mock；stdio 服务）
├─ custom_adapters/  自定义适配器目录（自动加载；见 ADAPTER-GUIDE.md）
├─ chunfeng_core/   状态机、安全总督、事件队列、协议校验（随包带入）
├─ tools/           源仓库工具：占位立绘生成、冒烟、打包、设备回放与卫生检查脚本（对外发布 zip 仅带安装辅助脚本）
├─ tests/           源仓库单测与集成测试（含 M1–M4 回归；对外发布 zip 不含）
├─ core_tests/      源仓库核心单测（对外发布 zip 不含）
├─ docs/            架构、安全状态机、事件协议文档（对外发布 zip 不含）
├─ .github/workflows/  CI 与 Release 工作流（对外发布 zip 不含）
├─ ADAPTER-GUIDE.md 自定义适配器接入指南
└─ docs/screenshots/ 源仓库实机截图（对外发布 zip 不含）
```

对外发布包根目录另有 `surfcore-extension/surfcore-chunfeng-carrier/`（SurfCore 第三载体扩展与修改版核心文件）和 `install_surfcore_carrier.py`；SurfCore 改动副本与上游备份不在 `chunfeng-m5/` 内。

核心状态机、上限、事件队列来自随包的 `chunfeng_core/`（M1/M2），界面层没有重新实现安全判定。所有对话/状态/设备变化都通过 `EventQueue` 串行落入 `SessionMachine`；同一时间戳的停止类事件优先（见 `contracts/m3-event-queue.md`）。

**协议**：WebSocket 信封 `{v:1, type, id, ts, payload}`，事件包括 `state.snapshot`、`device.state`、`message`、`error`、`pong`。停止入口包括页面上的停止按钮（通过 WS 发送 `stop.request`）以及核心的 `session_cap` 连续活跃到点自动停机；`POST /api/debug/action` 只接受 `connect` / `disconnect`，`/api/mock` 也只接受 `connect` / `disconnect`；模型输出、聊天、语音、页面断开、热键都不触发停止。核心通过 `DeviceClient` 把 `set` / `stop_all` / `arm` / `heartbeat` 以 `device.schema.json` 信封发给设备守护；守护侧还有独立上限、租约、节拍和心跳看门狗，管道断开会自动归零退出。

**人设/Brain**：`brain.py` 的 `BrainProvider` 是可替换口；`SurfCoreBrain` 在发现宿主时调用 SurfCore `pet-api/chat` 并把 `device_intents` 交给核心安全层；`ModelBrain` 只在未走 SurfCore 时负责 OpenAI 兼容请求；`PlaceholderBrain` 最后兜底。上下文包装由 `persona.ContextProvider` 统一处理，界面来源显示 `builtin` / `surfcore` / `local`，契约对应 `contracts/persona-provider.md`。

**与总纲的说明**：总纲提到 FastAPI；M3 为了本地零依赖运行，本机 HTTP/WS 用 Python 标准库实现，对外协议和核心边界不变，后续替换实现不影响已有契约。

## 本地 API

- `GET /`、`GET /static/*`：界面与资源（无外部 CDN、无网络请求）。
- `GET /api/state`、`GET /api/history?limit=50`、`GET /api/debug`、`GET /api/settings`
- `GET /api/auth/status`（是否需要配对；公开）、`POST /api/auth/pair` `{"code": "ABCD-EFGH"}`（配对并设置 Cookie）、`GET /api/share/info`（仅本机回环可看手机地址与配对码）、`POST /api/share/reset`（仅本机回环可重置配对码并让已配对手机失效）
- `GET /api/memories`：列出本地记忆
- `GET /api/device`：当前设备、后端、最近扫描列表与设备守护状态
- `POST /api/settings`（如 `{"age_confirmed": true}`）
- `POST /api/settings` 的模型配置键：`brain.provider`（auto/surfcore/builtin）、`model.enabled`、`model.base_url`、`model.name`、`model.api_key`（只写：非空保存为 DPAPI 密文 `model.api_key_enc`，空串清除，设置接口不回显明文）
- `POST /api/memories` `{"text": "...", "kind": "偏好|约定|边界|其他"}`、`POST /api/memories/update` `{"memory_id": 1, "text": "...", "kind": "偏好|约定|边界|其他"}`、`POST /api/memories/delete` `{"memory_id": 1}`
- `POST /api/settings` 的 `{"device_backend": "mock"|"intiface"|"dk-ptpro"}`
- `POST /api/device/scan`（空对象 `{}`）、`POST /api/device/connect` `{"device_id": "..."}`、`POST /api/device/disconnect`
- `POST /api/mock`（`action`: `connect` / `disconnect`）
- `POST /api/debug/action`（`connect` / `disconnect`）
- `GET /api/rhythm/state`、`POST /api/rhythm` `{"motion": 0..1, "playing": true|false}`：M7 本地视频节奏（运动量→设备强度；暂停不发归零意图）
- `WS /ws`：界面协议。

**本机服务边界**：默认只监听 `127.0.0.1`；启用 `--share` 后才监听 `0.0.0.0`，但来源仅允许本机回环与 Tailscale 私有地址。GET/POST/WS 都校验 Host、Origin 与 `Sec-Fetch-Site`，写接口还要求 `Content-Type: application/json`；分享模式下非本机 API/WS 必须携带配对 Cookie（HttpOnly、SameSite=Strict），配对失败按 IP 限速（10 分钟内最多 8 次失败）。跨站网页和其他来源不能读写本机 API 或发起 WS。WS 出站经独立写线程和有界队列，慢客户端不会在应用锁内阻塞停止入队和状态处理。

## 测试与验证

> 以下验证命令需在**源仓库**的 `chunfeng-m5/` 目录（含 `tests/`、`core_tests/`、`tools/`）运行。对外发布 zip 只含运行所需文件，不包含测试、截图和实验工具；需要复核时请使用源仓库或审查包中的干净源码快照。

```powershell
# M5 全部测试（界面/核心/设备适配器/人格模型记忆）
cd chunfeng-m5
python -m unittest discover -s tests -q

# 核心测试（34 个）与契约自检（57 条向量，随包 contracts/）
python -m unittest discover -s core_tests -q
python contracts\tools\check_contracts.py
```

真实 WS 冒烟（先启动服务，再另开终端）：

```powershell
python tools\smoke_live.py 8799
```

封顶全流程冒烟（会写 `age_confirmed=true`，只用于临时测试库的 Mock 服务）：

```powershell
# 终端 1：用临时库启动干净实例
python start_chunfeng.py --port 8791 --db data\clean-check.db --device mock --no-browser
# 终端 2：年龄确认 → 聊天 → AI 驱动 → 手动接管 → 停止继续聊 → 断开重连 → 屏幕默认关闭
python tools\smoke_full_flow.py 8791 --expect-clean
```

当前验证结果：Spring **238** 项通过；核心 **34** 项通过；契约自检 OK（57 条向量、12 条协议样例、15 条设备样例）；`node tests/web_smoke.mjs` 通过。SurfCore 侧 `scripts/test-memory-card.mjs` 32 项、`scripts/test-core-rev-sync.mjs`、`scripts/test-memory-card-wiring.mjs`、`scripts/test-purpose-wiring.mjs`、`scripts/test-persona-layers.mjs`、`plugins/surfcore/scripts/test-pet-chat.mjs` 均通过；另用独立 Node 临时状态目录验证了 `pet-chat.js` 的 `sessionId` 分支历史读写与清理隔离。测试覆盖启动器/端口保护/正式默认值、桌面快捷方式安装脚本存在与指向校验、模型请求/回退、记忆与人格来源、SurfCore 第三载体/事件/主动搭话、SurfCore host.json 协议版本与插件版本契约（过旧/过新/缺字段拒绝，自动模式明确降级，仅 SurfCore 模式明确报错）、设置页在 SurfCore 可用时隐藏重复本地兜底配置、设备事件存储、按钮唯一停止、AI 控制灵敏度（范围校验/原子回滚/仅缩放 AI 对话意图/手动控制不受影响/报告原始意图与安全上限截断）、M5.5 屏幕共看（抓取/云端同意绑定与强制重确认/自主评论/开发管理员模式全链路不写记忆）、自定义立绘导入/扫描/删除、Tailscale 手机访问（来源/Host/Origin 拒绝、配对 Cookie 30 天过期、WS 401/101、配对限速、本机重置配对并让旧 token 失效、状态文件 DPAPI 加密/版本 2/轮换/过期重配对）、M7 本地视频节奏（运动量映射/暂停不归零/手动接管失效/停止阻断）、多会话分支（SQLite 隔离/旧数据迁移/SurfCore sessionId 透传/清空与删除边界）、设备开机自动发现/自动连接/手动断开暂停/重新扫描恢复、自动连接扫描退避（4/8/16/30/60 秒封顶）、真实设备连接后模型主动感知（不重复触发/断开重连可再次触发/Mock 不触发/无模型不排队）、已连接设备缓存（记忆列表重启保留、单击直连不重新扫描、审计不泄露地址）、chunfeng-web 扩展的状态查询/启动/停止/健康检查托管生命周期、每用户数据目录/旧数据迁移一次/管理令牌关闭接口/关闭前设备归零、可移植配置（缺 projectDir 明确报错、默认 share=false、SurfCore 春风载体兼容检查）等；界面截图留在本地工作区（含真实聊天，故不纳入审核包）。
- 打包与卫生检查：`python tools/build_public_release.py --out dist/chunfeng-public-release-draft.zip` 生成公开版 zip，`python tools/build_dsh_plugin.py --source plugin-src --dist dist` 生成 DSH 插件包（条目/文件数以构建脚本实际输出为准，并自动通过卫生门禁），两者均通过 `package_hygiene.assert_clean_zip`（无个人路径/密钥/裸 9 位标识/残留 db·log·音效）；`.github/workflows/ci.yml` 与 `release.yml` 使用仓库内 `plugin-src/` 和显式 `--source/--dist/--out` 路径，不依赖工作区同级目录；首次推送到真实 GitHub 仓库后需确认一次运行结果。
- 模型回合失败不会把人晾住：自动重试一次；仍失败时错误写入 `machine.last_error` 并在对话历史落一条系统提示（用户消息保留，可直接重发），同时广播错误事件。
- 模型偶尔会直接回自然语言而不是 JSON：会按纯文本回复 + 空设备意图正常显示；只有畸形 JSON 才报「不是合法 JSON」并触发重试。

## 当前边界（未做 / 已留口）

- **真实设备**：M4 已有 Intiface + DK-PTPRO 适配器、连接引导与设备守护桥；DK-PTPRO 的手动驱动/停止/恢复已实测，真实模型驱动 DK-PTPRO 持续输出与停止也已实测，2026-12-23 当前版本完成全流程复查（见 `M6-验收说明.md` 第十、十一、十六节）；Intiface 真机链路与真实体感安全默认值定稿仍需补测。
- **模型与 SurfCore 实机**：M5 已接入 SurfCore 第三载体与本机 OpenAI 兼容模型；自动化测试用假 SurfCore HTTP 宿主验证发现/鉴权/对话/意图链路，本机已用真实 DeepSeek 账号验证模型输出格式容错，真实 SurfCore `status` / `chat` / `events` 也已完成连通探针。**真实模型质量与 SurfCore 目的系统在「春风载体」下产出主动搭话**仍需在 SurfCore 设置里把载体切到春风后完整联调；缺失或不可用时设置页会显示原因，不会静默伪装。
- **SurfCore 侧改动与安装**：M5 依赖的 SurfCore 侧第三载体改动（`pet-chat` / `pet-purpose` / `pet-api` / `bridge` / 客户端 UI，以及新增的 `chunfeng-web` 托管扩展与 `extensions.js` 的 `onDispose` 钩子）已经直接改在本机 SurfCore；本项目随包包含经核对的本机修改文件快照（`surfcore-extension/surfcore-chunfeng-carrier/`），不含完整 SurfCore 源码；部署到别的机器时按 `审核说明.md` 同步这组文件或重新打补丁。文件镜像已与本机 SurfCore 对齐；本机运行中的 SurfCore 已重新加载新扩展并实测托管启动/状态/重启；其他机器如果运行中的插件未更新，重启 DSH/SurfCore 或执行扩展 `reload` 即可加载。旧的只读快照扩展 `surfcore-extension/chunfeng-bridge/` 保留作缺省兜底，不再承担主路径。
- **沉默续句**：只在「仅内置 + OpenAI 兼容模型」模式下生效，且只在 `active` / `connected` / `stopped` 状态（旧 cooldown 兼容）；SurfCore 模式由 SurfCore 的目的机制负责主动表达。它不产生设备意图，也不替代真正面向真实用户的对话预期。
- **屏幕共看（M5.5 实验性）**：需先在「设置 → 屏幕共看」开启并配置**视觉模型**；内容审核模型已移除。视觉通道默认是「DSH 当前模型（复用现有大脑）」：直接通过 SurfCore 调用 DSH 当前可看图的模型，不必另填地址/模型/Key。**即使默认通道也可能通过 DSH 当前模型把画面发送到云端，请勿把他人、密钥、聊天记录等隐私内容框入共享区域；若当前 DSH 模型在云端，开始前必须明确勾选「我已知晓并同意」的云端同意，未勾选时开始会被拒绝。** 云端同意绑定开始时的视觉目标（提供方/模型/地址），撤回同意、切换视觉提供方/地址/模型、或 DSH 当前模型变化都会暂停共看、清空当前画面与 session，必须重新确认后开始。判断是否本机模型看显式本机声明或真实的回环 endpoint，不按 provider id 正则猜测；无法确认时按云端处理。也可以从预设下拉选择本机外部视觉模型：Ollama（11434）、LM Studio（1234）、vLLM（8000）、Xinference（9997）；外部视觉地址为非回环地址时同样必须勾选云端同意。浏览器选择共享时请选「整个屏幕」，再在预览里拖动框出播放器所在区域并点「开始看框内」；之后可以切到别的播放器看，浏览器保持打开、不要最小化即可（页面失焦/切出不再自动暂停）。只抓取框内画面、不抓声音；Spring 本机只把原始帧保存在内存（不写自己的磁盘、不进 SQLite），但通过 SurfCore 调用 DSH 时，图片需先交给 DSH 附件服务，DSH 会把临时附件写入 `~/.dsh/attachments` 并在调用后尽力清理；崩溃或拿不到宿主路径时可能残留。停止或暂停即清空内存帧。眼睛和嘴巴共用同一场对话：普通聊天和屏幕评论通过同一模型锁串行执行，正在聊天或模型忙时屏幕主动评论自动让位、不抢话；评论会带上当前对话上下文，主聊天也会带上当前画面和共看状态，避免前后矛盾。普通聊天每次附图前都会重新校验共看状态与云端同意，不满足时剥离旧画面并暂停共看，不会用旧帧拖垮文字聊天。屏幕主动评论由视觉模型自行决定是否开口，空回复保持安静，4.5 秒下限只是最短发言间隔而非催促频率。会话观看满 30 秒且开启自动记忆时，停止后会请模型生成一句不超过 200 字的非露骨摘要写入 SurfCore 的春风载体记忆，可在设置里关闭；停后换一轮不会把旧摘要写进新会话。视觉模型不可用时会暂停，不会静默退回文字总结。真实 DSH 云端视觉模型已实测走通（需显式云端同意）；M5.5 未包含视频文件/窗口音频。
- **开发管理员模式**：设置顶部可开启，只影响本机春风发出的聊天/屏幕评论/摘要/亲密事件，不写入 SurfCore 记忆卡（仍保留当前会话的聊天上下文）；已有记忆不会被清除，正式陪聊前请关闭。用于测试和验收，避免实验内容污染长期记忆。
- **手机访问**：当前已实现的是「手机浏览器连电脑上的春风」，需电脑端以 `--share` 启动并保持运行，Tailscale 只作为私有传输通道；Android 独立 APK、离线独立运行、手机端直连设备仍未实现，见 `ROADMAP.md` 第 4 节。
- **视频节奏（M7 首版）**：仅本地视频运动量→设备强度快层（约 0.8 秒采样、平滑、700ms 节流）；不接云端视觉语义、不接视频声音、不做镜头/动作识别；暂停/关闭面板不归零，仍由红色停止按钮、掉线或看门狗兜底。节奏只在 AI 控制且设备连接时生效；手动接管后自动失效；尚未在真机上做节奏强度和体感确认。
- **其他后续**：排行榜、云端账号/跨机同步、手机原生端、身体传感器、自定义人设等只保留表/接口/协议位置，不在 M5.5 实现。
- **语音转文字**：M3 已做浏览器端按住说话转文字（依赖浏览器提供的识别服务，可能外发音频，不保存录音）；服务端本地 STT/语音回复仍留到后续，不作为即时停止的替代。
- **立绘**：主界面立绘下拉可选「表情占位」（neutral/soft/tsun/concerned 随状态切换）、内置原图 `deepseek-maid`（DeepSeek 娘原图），以及自定义图片。原图来自 [ZipZipPipe 的 Pixiv 作品《AI娘化》](https://www.pixiv.net/artworks/148186519)（1152×2048，白底），角色原型为 [上善无形 / 上善](https://space.bilibili.com/4456176)，整理来源为 [shuaizenge/ai-girls](https://github.com/shuaizenge/ai-girls)。绘师采用 **CC BY-NC-SA 4.0**（署名、非商业、相同方式共享），公开分发请保留「上善无形原型 / ZipZipPipe 绘」署名与许可声明，不可商用（作者许可说明见 [NOTICE](https://github.com/shuaizenge/ai-girls/blob/0e4d101171fa1ee6034288748343346131cff62c/NOTICE.md)）。用户提供的截图背景是展示画面叠加层，内置使用的是白底原始立绘文件。旧的 `fish-1/4/5/7` 四张候选立绘已从项目中全部移除。点「＋ 添加图片」可一次导入多张 PNG/JPG/JPEG/WebP/GIF（单张 ≤ 8MB），导入后自动切换到第一张成功导入的图片；也可以把图片直接放进本机数据目录的 `portraits/` 文件夹（默认是 `data/portraits/`，和数据库同级），主界面会在窗口获得焦点、打开设置或每 15 秒自动扫描并显示。自定义图片按实际文件内容校验格式，ID 为 `user-<文件名>`，选择会写入本机设置；未找到文件时回退到表情占位。选中任意非默认立绘后可用「删除当前」移除：自定义图片会从本机磁盘删除，内置立绘只是从本机可选列表隐藏（安装包内文件保留，删除记录保存在本机设置）；「表情占位」不可删除。自定义图片的版权由导入者自行负责。
- **安全默认值**：强度 20 / 单条 3000ms / 最小间隔 700ms / 看门狗 2000ms 仍是真机实测前的暂定值，不可由模型/对话/人设改。运行时不进入冷却，`cooldown_ms` 仅作兼容字段（默认 0，不生效）；设备连续活跃使用到 `session_cap_ms`（默认 20 分钟）会自动停机，聊天/待机不计时，空闲 2 分钟归零；界面显示“已运行 mm:ss / 20:00”，自动停机后需手动恢复。
