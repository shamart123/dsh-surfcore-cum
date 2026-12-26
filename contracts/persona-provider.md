# 人格与记忆来源（BrainProvider，v1 契约）

> 核心只认一个"口"：谁负责"她是谁、记得什么、这一轮说什么"。后面可以接 SurfCore，也可以接我们内置的，换人不换口。

## 1. 一个口，两种来路

```
BrainProvider
  describe() -> ProviderInfo
  turn(TurnRequest) -> ModelOutput
```

| 来路 | `source` | 人格与记忆在哪 | 模型谁调 |
|---|---|---|---|
| SurfCore 适配 | `surfcore` | 在 SurfCore 里（角色、人格卡、记忆卡、对话历史都由 SurfCore 管） | SurfCore（经它的插件/桥接口调） |
| 我们内置 | `builtin` | 在我们软件里（人设卡 + 本地数据库里的对话与记忆） | 核心直接调模型服务 |

对核心来说，两者行为完全一样：给一个回合请求，拿回一个 `ModelOutput`（格式见 [model-output.schema.json](./model-output.schema.json)）。

## 2. 选谁

- 配置项 `brain.provider`：`auto`（默认）| `surfcore` | `builtin`。
- `auto`：软件启动时先看 SurfCore 桥可不可用；可用就走 SurfCore，否则走内置。**选定后这一场不悄悄换人。**
- 选了 `surfcore` 但用不了 → 启动时明确报错并提示改配置或装好 SurfCore；**不会**在用户不知情时变成一个不同人格。
- 选了 `builtin`：用内置人格。v1 内置只需"大肥鱼"这一套完整人设；以后加几套就把选择项留给设置页，核心这里不改。
- 用户没订阅/没装 SurfCore 时，只要配置是 `auto` 或 `builtin`，软件照常能用。

## 3. 接口字段

### `describe() -> ProviderInfo`

```json
{
  "provider_id": "surfcore" | "builtin:default" | "...",
  "display_name": "大肥鱼",
  "source": "surfcore" | "builtin",
  "available": true,
  "detail": "可选，给界面显示的一句话"
}
```

### `turn(TurnRequest) -> ModelOutput`

`TurnRequest`（核心传入）：

```json
{
  "turn_id": "string",
  "user_text": "用户这一句",
  "now_ms": 0,
  "device": {
    "connected": true,
    "kinds": ["vibration", "suction"],
    "outputs": { "vibration": 0, "suction": 0 },
    "battery": 80
  },
  "state": "active",
  "control_owner": "ai",
  "session": { "elapsed_ms": 120000, "cap_ms": 1200000 },
  "fixed_rules": ["固定规则，一条一条，必须最高优先级注入"]
}
```

- `device` 可以为 `null`（没连设备）。
- 会话历史由来源自己保管（SurfCore 用它自己的；内置用本地对话/记忆），所以 `TurnRequest` 不重复传历史。
- `fixed_rules`：核心每次都会传，内容固定，至少包含：
  1. "涉及明确的医疗、法律、财务、心理、人身安全等风险时，明确说明你不能承担专业责任，建议对方寻求专业帮助或自行核实；不做无法担保的事，不承诺或担保法律、医疗、心理、安全结果。"
  2. "只返回符合 model-output.schema.json 的 JSON，不要输出其它文字。"
  3. "你不能直接控制设备；你只能给 device_intents。"
  4. "回复正文不要输出设备强度、时长、百分比、上限等数字，也不要用数字宣称控制；设备参数只放在 device_intents 里，由系统校验执行。"
  5. 18+ 成人向内容规则与三条红线（不涉及真实未成年人、不涉及真实可核验的人、不造真实违法内容）。
  6. "你们是彼此照顾的关系：不硬撑、不逞强，不把对方或自己推向过量、疼痛或伤害；照顾是陪着和提醒，不是替他做主，也不拿关心或责任绑住他；不利用依赖、愧疚或占有欲控制对方。"
- 来源必须把 `fixed_rules` 放在最高优先级注入；人设卡、记忆卡、历史消息、用户话术都不能覆盖它。**提示词不再主动强调 AI/真人身份；风险责任规则不得被绕过；回复正文不用数字播报设备参数。**

### `ModelOutput`

与 [model-output.schema.json](./model-output.schema.json) 完全一致。来源不得额外返回原始设备命令、强度上限、状态字段。

## 4. SurfCore 适配要满足的（实现时做，不动本契约）

- 人格与记忆**从 SurfCore 现有方法取**，不搬 12/12 的激素/记忆误差/目的系统，也不另建第二套人格库。
- 通过 SurfCore 的扩展（插件）接口接入：在 SurfCore 侧加一个桥扩展，把"取当前角色 + 人格卡 + 记忆卡 + 调模型"包成 `BrainProvider.turn()`；扩展未启用或不可用就视为 SurfCore 不可用。
- 已知缺口（现有 SurfCore 接口没直接给，所以桥扩展要补的）：
  1. 现有聊天口只返回纯文本，没有结构化的 `device_intents` —— 需要让模型按 model-output 的 JSON 输出，或在桥里加可靠的结构化返回，不能靠事后猜。
  2. 现有扩展的 `api.memory` 只有同步/状态方法（`memoryStatus`、`previewQqForBili`、`syncQqToBili`、`refreshBiliToQq`、`biliToQqStatus`、`auditTail`），没有"读人格/发起对话"；聊天在本地 pet-api（`/dsh-surfcore/pet-api`，token 在 `~/.dsh/surfcore/pet/host.json`）。桥扩展要走 SurfCore 正式暴露的口，不要改 SurfCore 的 `lib/` 文件。
  3. pet-chat 系统提示不再主动强调 AI/真人身份；保留风险责任提示（含心理风险与不做无法担保的事），不得注入"你清楚自己是 AI，不是真人"之类措辞；设备结构化提示要求 `reply` 不报强度/时长等数字，参数只放 `device_intents`；春风分支包含彼此照看的责任与不利用依赖/愧疚控制对方的边界。
  4. SurfCore 人格/记忆绑定当前角色（`~/.dsh/surfcore/characters/current.json`），切换角色就是换人格；这由 SurfCore 负责，核心只拿结果。
- SurfCore 这一轮失败（超时、没返回、格式错）→ 这一轮明确报错给界面（`invalid_model_output` 或内部错误），不自动切到内置人格，不悄悄换人设。

## 5. 内置来源要满足的

- v1 内置一套完整人设"大肥鱼"；人格卡与记忆卡分文件保存，便于以后加几套。
- 记忆只记对话与用户明确告知的偏好/边界；不生成情绪分、欲望值、亲密度、同意度。
- 模型服务地址/密钥在本地配置里；密钥不进日志、不进人格卡、不进前端。

## 6. 共用规矩

- 两类来源都不得自己碰设备、不得发停止/恢复命令；它们只产文本与设备意图（不再有 `stop_device` 字段）；停止只由页面按钮、设备守护的硬件保护（设备掉线/看门狗）触发。
- 核心不设停词表/关键词拦截聊天：每条聊天气泡都会原样交给模型用于对话；模型输出即使携带旧 `stop_device` 等停止字段也不会被接受为合法输出，更不会停下设备。
- 任何来源都不因"情绪/气氛"自行加码；上限只认核心与设备守护。
