# 春风第三阶段 · M0 契约包（v0.1 草案 · 第 2 稿，待复核冻结）

> 2026-12-17 · 只定"程序之间怎么对话"，不写业务实现。
> 阅读顺序：本页 → 状态机规矩 → 三张格式表 → 人格与记忆来源 → 测试向量。

---

## 1. 这包东西是什么

**契约 = 程序之间的暗号本**：什么消息、什么格式、收到之后必须做什么。

这里**没有**界面，没有提示词全文，没有数据库表设计，也没有能跑的业务代码。

M0 只做"契约"这一个结构：把几条边界钉死。后面的界面、核心、设备守护、人格来源各写各的，最后用同一套测试向量对答案。两边对不上，就是有人没按暗号本写——不靠临场补丁凑。

## 2. 契约有哪些（边界 + 文件）

| 边界 | 文件 | 用大白话说 |
|---|---|---|
| 会话规矩与停止 | [session-state.md](./session-state.md) | 什么时候算在运行、怎么停、停了怎么恢复、上限是多少 |
| 界面 ↔ 核心 | [protocol.schema.json](./protocol.schema.json) | 浏览器页面和本机服务之间发什么消息 |
| 核心 ↔ 设备守护 | [device.schema.json](./device.schema.json) | 本机服务和"唯一碰设备的手"之间发什么消息 |
| 模型输出 | [model-output.schema.json](./model-output.schema.json) | AI 每回合只准回什么：一句话 + 几条设备意图 |
| 人格与记忆来源 | [persona-provider.md](./persona-provider.md) | 人格与记忆从 SurfCore 来，或从我们内置的来，核心只认同一个口 |
| 怎么算对 | [test-vectors.json](./test-vectors.json) | 目前只覆盖核心状态机的固定用例：给什么输入，必须得什么结果（格式见第 7 节） |
| 向量文件格式 | [test-vectors.schema.json](./test-vectors.schema.json) | 校验上面那套向量文件本身的结构 |

## 3. 人话小词典

- **核心**：本机服务里的"管家"，管对话、状态、上限、审计；不直接碰设备。
- **设备守护**：单独一个常驻程序，唯一能碰硬件（或 Mock 假设备）的；核心卡住或掉线，它自己会把输出归零。
- **安全总督**：核心里的裁判，只管上限、停止、手动接管；模型碰不到它。
- **意图**：模型只准说"我想让它震动、多强、多久"，不能直接发硬件命令；执行前还要过裁判。
- **Mock**：假设备，用来把停止、掉线、上限这些路径全测穿，不依赖真硬件。
- **人格与记忆来源**：一个统一的"口"。有 SurfCore 就接 SurfCore，没有就用我们内置的；核心只认这个口，不关心后面是谁。

## 4. 已经钉死的 v1 规矩（摘要）

1. **当前状态四个**：`idle` 没连设备 → `connected` 连上没启动 → `active` 正在运行（AI 或手动）→ `stopped` 停了，必须手动恢复；`cooldown` 仅保留作旧版本持久化兼容，运行时不再进入。
2. **停是最高的**：页面停止按钮、看门狗、设备掉线（另含设备守护内部 shutdown 日志）触发即进 `stopped`，清空待发命令、设备归零、写审计、不打断对话、恢复必须手动；`session.resume` 直接回到 `connected`。会话连续活跃使用达到 `session_cap_ms`（默认 20 分钟）也会由核心自动停机，进入同样的 `stopped` 并需手动恢复；聊天/待机（设备输出为 0）不计时，空闲 2 分钟归零。聊天文本、模型输出、语音、热键、界面断开不触发停止。细则以 [session-state.md](./session-state.md) 为准：`connected` 时设备掉线回 `idle`、界面断开不改变状态。
3. **上限在代码里**：强度上限暂定 20/100、一次暂定最多 3000 毫秒、两次命令暂定至少隔 700 毫秒、心跳断了暂定 2 秒归零。**这些数值要真机实测后再定稿**，目前只是暂定默认值；模型和对话始终改不了它们（行为规则是契约，数值可配置）。`session_cap_ms` 默认 1200000（20 分钟），按设备连续活跃输出时长累计；到点自动停机（reason `session_cap`）并需手动恢复，停止入口为页面红色按钮、`session_cap`、以及系统/看门狗/设备失联兜底。
4. **模型只出意图**：每回合返回 `{reply, device_intents}`；格式不合格的整条不采用；强制度和时长超了由安全总督钳到上限；设备不支持的种类只丢那一条（回话与其余合法意图照常）。
5. **手动优先**：用户接管后 AI 的设备意图一律不执行（聊天照常），只有用户手动点"还给 AI"才切回；接管时清掉 AI 没发完的命令，交还时清掉手动没发完的命令；正在执行的那条照自己时长走完或等停止。
6. **人格与记忆可替换**：先试 SurfCore，没有（没订阅/没装/不可用）就用内置默认（大肥鱼）或我们做的几套；核心只认 `BrainProvider` 这个口。
7. **不量化抽象**：契约里没有任何情绪分、欲望值、亲密度、同意度；只有物理量（强度/时长/电量）和状态。
8. **AI 知道自己是 AI**：固定规则由来源（SurfCore 适配或内置）最高优先级注入，不可被人设卡、记忆、用户话术盖掉。

## 5. 留给后面结构的（现在不碰）

- 界面长什么样 → M3
- 提示词全文、人设卡定稿 → M5
- 数据库表设计 → M2
- SurfCore 具体接入实现 → 在 persona-provider 这份口的约束下做，不动本契约
- 手机、云账号、排行榜、语音、屏幕/视频、传感器 → 只留口，不实现

## 6. 已定 / 待定（都说人话）

- **已定**：运行时不进入冷却（`cooldown_ms` 仅保留为协议兼容字段，不再生效）；手动点恢复直接回 `connected`；回到 `connected` 后仍然要手动点开始，不会自动恢复运行。
- **待真机实测**：强度上限、单条时长、命令间隔、看门狗超时这几个安全数值目前只是**暂定默认值**（20/100、3000 毫秒、700 毫秒、2000 毫秒），先按这套写契约和向量，等你拿真设备试过后再定。契约只锁定行为（钳制、强制停、间隔、看门狗归零、活跃时长累计等），这些数全部通过 `caps` 传入，不改逻辑。`session_cap_ms` 默认 1200000（20 分钟）：只累计设备实际活跃输出时间，聊天/待机不计时，空闲 120 秒归零；达到上限自动停机并需手动恢复。
- 真机实测后要改数值：更新 `defaults.caps`（以及受影响的向量）即可，不用动状态机结构。

## 7. 测试向量怎么用（给实现和验收的人看）

[test-vectors.json](./test-vectors.json) 是一组固定剧本。每条：

- `initial`：开局状态（`state`、`device_connected`、`control_owner`、`stop_reason`、`elapsed_ms`，以及可选的 `caps` 覆盖）。
- `steps`：按时间顺序发生的事。`advance_ms` 表示先把时钟走多少毫秒，再发生 `event`。
- `expect`：最后必须满足的结果（只列要检查的字段，没列的不管）。
- `checks`（可选）：中途检查，`[{"after_step": 1, "expect": {...}}]`，`after_step` 从 1 数。

**范围声明**：这一套目前只盖**核心会话状态机**这一条边界；界面协议信封与状态回包、设备守护（`device.schema.json`，如心跳正常路径、`arm`）、人格来源（`persona-provider.md`，含 SurfCore 桥）的向量还没写。跑过这套向量不代表所有边界都被验收。

**向量里的 `message` 是什么**：只写 `{type, payload}`（省略信封）。harness 要按 [protocol.schema.json](./protocol.schema.json) 补上 `v:1`、`id`（如 `vec-<case id>-<步序号>`）、`ts`（当前逻辑时钟毫秒），再交给状态机；严格实现必须按补全后的完整消息校验。

**开局状态（`initial`）默认值**：

- 必须写 `state`、`device_connected`；`state="active"` 时必须写 `control_owner`（`ai` 或 `manual`）。
- 没写的字段用默认值：`control_owner=null`、`stop_reason=null`、`elapsed_ms=0`；设备各通道输出为 0；待发队列为空；`last_command=null`；审计为空；`model_calls=0`。
- `elapsed_ms` 是开局时累计的设备活跃时长（只在 `active` 时有意义，默认 0）；核心在 `timer.tick` 时按设备实际输出时长累加，聊天/待机不计时，空闲 120 秒归零；达到 `session_cap_ms` 自动停机。
- `initial.caps` 是**逐键合并**到 `defaults.caps` 上：只写要改的键，没写的键保留默认（例如只写 `cooldown_ms` 时，其余上限仍是 20/3000/700/1200000/2000）。
- 向量不能直接写 `stop` 或 `session` 对象（`initial` 的 schema 不允许这两个字段）。若 `initial.state="stopped"`，harness 一律用 `stop={reason: initial.stop_reason 或 "button", at: initial.stop_at 或 0, manual_resume_required: true}` 合成；若 `initial.state="active"`，harness 一律用 `session={id:"vec-<case id>", started_at:0, cap_ms: initial.caps.session_cap_ms 或默认值}` 合成。剧本只比较 `expect` 里列出的字段，未要求比较的合成细节不影响断言。
- `session_started` 的含义是"这个剧本结束时当前有没有一场正在进行的会话（`session` 非空）"，不是"曾经开始过"；开局就是 `active` 的剧本视作已有一场会话。
- `audit_contains` 只检查列出的每一条是否在审计里出现过。
- `expect.error_code` 记录**本剧本里最后发出的 error 的 code**；一旦出现错误，不会因为后续成功事件而清空（没出过错就是 `null`）。

**时钟约定**：

- `advance_ms` 只把逻辑时钟往前拨，**不会自动触发任何到期事件**；到点的事必须由剧本显式写出来：`timer.tick`（命令到期/待发命令到点/活跃计时累计）、`timer.cooldown_end`、`watchdog.timeout`、`timer.session_cap`（旧事件兼容；active 时触发自动停机）。
- 每个事件（含它触发的动作）同步处理完才进入下一步；`expect` 在最后一步同步处理完后、任何后续计时器之前检查。
- `timer.tick` 先处理到期的通道归零，再发放到点的待发命令。`watchdog.timeout` 的阈值是**达到** `watchdog_ms`（≥ 2000 毫秒）。
- **每次 `timer.tick` 最多只发一条待发命令**（队首）；发完这条后，下一条的间隔从这条的**实际下发时刻**重新起算，逾期不追补、不排空。`timer.cooldown_end`、`watchdog.timeout`、`timer.session_cap` 只在达到阈值后生效；提前/未达阈值的事件属于非法剧本。**`timer.tick` 不是权威到期证明**，它只提供一次推进机会，实现仍必须按逻辑时钟检查通道到期、`min_interval_ms` 节拍、活跃时长累计和队首再行动，不能凭一个提前的 tick 绕过等待。
- `turn.reply` 处理完时，首条合格且在节拍上允许的命令必须**立即下发**（不需要再等一个 `timer.tick`）；之后的命令由 `timer.tick` 在达到 700 毫秒间隔时发出。节拍起算点是上一条命令的**下发时刻**，同设备所有种类共用；到点的命令可以覆盖仍在生效的旧命令。
- 模型输出格式不合格：整条不采用（`invalid_model_output`）；格式合格但某种类不支持：只丢那一条（`unsupported_capability`），`reply` 和其余合法意图照常；队列满：新到的命令逐条被拒（`queue_full`），已排队的不受影响。

**事件词汇**（剧本里能发生的"事"）：

| event | 意思 |
|---|---|
| `device.connected` / `device.disconnected` | 设备连上 / 掉线 |
| `message` | 界面发来一条消息，`message` 字段只写 `{type, payload}`（省略信封，见上） |
| `turn.reply` | AI 回合返回，`payload` 是模型输出（见 model-output.schema.json） |
| `ui.disconnected` | 最后一个浏览器页面断开 |
| `watchdog.timeout` | 设备守护心跳超时 |
| `timer.session_cap` | 旧版到点事件；active 时触发 `session_cap` 自动停机；正常由 `timer.tick` 累计活跃时长到点停机 |
| `timer.cooldown_end` | 冷却结束 |
| `timer.tick` | 时钟走到点：先把到期通道归零，再把到点的待发命令发出去 |
| `stop.hotkey` | 全局热键停止（核心内部事件，不走界面协议） |

**结果字段**：

| 字段 | 意思 |
|---|---|
| `state` / `control_owner` | 最终状态 / 控制权（`ai`、`manual`、`null`） |
| `stop_reason` | 停机原因；没停就是 `null` |
| `manual_resume_required` | 是否必须手动恢复 |
| `device_levels` | 各方格最终输出（0–100；0 表示归零） |
| `last_command` | 最后一条真正下发给设备的命令（种类、强度、时长） |
| `queue_empty` | 待发命令队列是否已清空 |
| `model_calls` | 这一条剧本里模型被叫了几次 |
| `error_code` | 见上；最后一次错误码（没出错就是 `null`） |
| `audit_contains` | 审计里至少应出现的停机原因 |
| `session_started` | 结束时当前是否有一场正在进行的会话 |

**错误码**：以 [protocol.schema.json](./protocol.schema.json) 里 `error` 的 `payload.code` 枚举为唯一来源（这里不再手抄一份）；对不上就说明剧本写错了。

**默认值**（剧本没覆盖时用）：`max_level=20`、`max_command_ms=3000`、`min_interval_ms=700`、`session_cap_ms=1200000`（20 分钟活跃时长上限）、`watchdog_ms=2000`、`cooldown_ms=0`；默认设备 `mock-1`，支持 `vibration` 与 `suction`。单条剧本可在 `initial.caps` 里逐键覆盖。

**数值状态**：`cooldown_ms=0` 是用户已定默认；其余五项上限（20/3000/700/1200000/2000）是**真机实测前的暂定默认值**，尚未定稿，实测后可直接用 `caps` 配置替换。

**契约自检**（零外部依赖，只看格式/引用/枚举，不代替 M1 harness 跑语义）：

```
python contracts/tools/check_contracts.py
```

它会核对：向量文件符合 `test-vectors.schema.json`；每条 `message` 补全信封后符合 `protocol.schema.json`；每条 `turn.reply` 符合 `model-output.schema.json`；`error_code` 在协议 schema 的枚举里；`stop_reason`、`audit_contains` 是合法的核心停机原因；`checks.after_step` 不越界；`active` 的开局写了 `control_owner`；以及各类协议/设备样例消息能过对应 schema。同时它还会逐字节比对 `chunfeng-core/tests/data/` 下的 `test-vectors.json`、`protocol.schema.json`、`model-output.schema.json` 三份快照与本目录是否一致——改契约必须同步改副本，否则自检失败。

## 8. 状态

- **v0.1 · 已冻结（2026-12-17，自审通过）**：已按审阅意见修正 R-01～R-07、D-01～D-05，补齐独立复核指出的 5 个 P1（tick 发放算法、计时事件前置条件、resume 错误优先级、停止后重连、队列满向量真覆盖），并修正二次复核指出的 2 个 P1（`timer.tick` 不再算权威到期事件；`stop_at` 纳入向量 schema 与断言，补齐 COOL-02/03/04 实际停止时刻、重复停止不重置、冷却已满直接恢复，及 LEVEL0-01 零强度命令语义）。当前自检 **55 条向量** 全部通过；已锁定的核心范围是会话状态机与停止语义。设备守护（含心跳正常路径）、人格来源/SurfCore 桥、界面协议状态回包仍为声明范围外，待各自阶段补向量。接下来进入 M1（Mock 假设备 + 安全总督 + 独立上限 + 看门狗，单测全绿）。
- **v0.1 更正（2026-12-17，M2 实现自审发现；同日经项目所有者逐条确认追认）**：`LEVEL0-01` 的触发聊天原本写「关掉」，但按 `session-state.md` 停词硬规则「关掉」在句首必须立即停止、不会交给模型，与向量想验证的「level=0 是普通命令」冲突。已将触发文本改为「调低」；向量语义（level=0 命令入队、占节拍、更新 last_command）不变。追认记录：项目所有者 2026-12-17 审查对话中确认接受该文本更正，并确认新增 `COOL-05`（见下条）。
- **v0.1 补充（2026-12-17，M2 审查整改）**：`COOL-05` 钉死「离线 `cooldown` 到点时设备仍离线 → 按 `device_lost` 进 `stopped`（`stop.at` 为当前时刻），不得变成 `connected`」。`session-state.md` 状态表与「离线冷却到点」补充规则同步写入这一行为；`COOL-05` 与三条原冷却向量一起覆盖冷却语义。当前核心向量共 **56 条**（原 55 条 + `COOL-05`）。`session-state.md` 第 7 节同时写入 M3 开场硬性要求「同一时刻停止优先」，以及 M3 核心事件队列必须保证该顺序。
