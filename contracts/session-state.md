# 会话规矩与停止（v1 规范）

> 这是"什么算在运行、怎么停、停了怎么恢复"的规则。界面、核心、设备守护都按这一份来判断对错。

## 1. 状态

| 状态 | 人话 | 谁在控制设备 | 能离开它的路 |
|---|---|---|---|
| `idle` | 没连设备 | 无 | 设备连上 → `connected`；任何停止 → `stopped` |
| `connected` | 设备连上了，还没启动 | 无 | 开始 → `active`；设备掉线 → `idle`；任何停止 → `stopped` |
| `active` | 正在运行 | `ai` 或 `manual` 二者之一 | 任何停止 → `stopped`；设备掉线 → `stopped`（原因 `device_lost`） |
| `stopped` | 停了；设备已归零；必须手动恢复 | 无 | 手动恢复（`session.resume`，且设备在线）→ `connected` |
| `cooldown` | **旧版本遗留的兼容状态**，不是正常运行时的新状态 | 无 | 仅用于读取旧数据库/初始向量：冷却计时结束且设备在线 → `connected`；冷却结束但设备离线 → `stopped`（原因 `device_lost`）；设备掉线 → `stopped`（原因 `device_lost`） |

补充规则：

- `control_owner` 只在 `active` 时非空；进入 `idle/connected/stopped/cooldown` 时一律置 `null`。
- `stop` 只在 `stopped` 时非空，记 `{reason, at, manual_resume_required: true}`；一旦离开 `stopped` 就清成 `null`。
- 开始一场（`session.start`）必须处于 `connected` 且设备在线；停着的时候直接开始会被拒：`must_resume_first`。
- 恢复（`session.resume`）的判定顺序：**设备不在线 → `device_not_connected`；否则状态不是 `stopped` → `not_stopped`；否则直接回到 `connected`**。不再计算冷却时间，恢复后不自动开始运行；要再次进入 `active` 必须显式 `session.start`。
- `session.start` 的判定顺序：**设备不在线 → `device_not_connected`；否则 `stopped` → `must_resume_first`；否则不是 `connected`（如 `active`、`cooldown`）→ `invalid_state`**；都通过才开。`controller="ai"` 令 `control_owner="ai"`，`controller="manual"` 令 `control_owner="manual"`。每次开始生成全局唯一的会话 id（含本次进程实例标识），重启后不会复用旧会话 id。
- `control.set` 只在 `active` 有效，其他状态返回 `not_active`（见第 3 节）。
- **连接类事件只更新设备在线标志，不绕过停机锁**：`device.connected` 只在 `idle` 时把状态变成 `connected`；在 `stopped`、`cooldown` 时只把 `device_connected` 置 `true`，状态不变（`stopped` 仍需手动 `resume`，旧 `cooldown` 继续等待其计时）；在 `active`、`connected` 时只把 `device_connected` 置 `true`，状态不变。`device.disconnected` 在 `idle`、`stopped` 时只把 `device_connected` 置 `false`、状态不变；在 `connected` 时变成 `idle`；在 `active`、`cooldown` 时按 `device_lost` 进 `stopped`。
- **旧 `cooldown` 到点**：`cooldown` 且设备离线时收到 `timer.cooldown_end`，按 `device_lost` 进 `stopped`，`stop.at` 为当前时刻，`manual_resume_required=true`。`cooldown` 期间 `device.connected` 只置在线标志、状态保持 `cooldown`，等 `timer.cooldown_end` 到达再转 `connected`。这些规则只服务旧数据/旧向量；运行中的 `stop.request`、`session.resume`、`session.start` 都不会进入 `cooldown`。

## 2. 上限（除保留字段外为真机实测前的暂定默认，可整体调，但不能靠对话/模型调）

| 项 | 默认 | 说明 |
|---|---|---|
| `max_level` | 20 | 强度 0–100，最高到 20；0 = 该通道关 |
| `max_command_ms` | 3000 | 一条命令最多持续 3 秒；到时间设备守护自动把该通道归零 |
| `min_interval_ms` | 700 | 同一设备两条命令至少隔 0.7 秒；来得太早的进待发队列，到点再发 |
| `session_cap_ms` | 1200000 | 设备连续活跃输出时长达到 20 分钟自动停机（`session_cap`），进入 `stopped` 并需手动恢复；聊天/待机不计时，空闲 120 秒归零 |
| `watchdog_ms` | 2000 | 核心每 500 毫秒给设备守护一次心跳；达到 2 秒（≥ 2000 毫秒）没心跳，设备守护立刻归零 |
| `cooldown_ms` | 0 | **保留字段，不再参与运行**；不进入冷却态，手动恢复直接回到 `connected` |

说明：表中其余数值都是真机实测前的暂定默认值，待实测后定稿；契约锁定的是行为规则（钳制、拒绝、间隔、强制停、看门狗归零），不是这几个具体数字。

- **钳制**：强度超出上限 → 钳到 `[0, max_level]`；时长超出 → 钳到 `[1, max_command_ms]`。
- **拒绝**：设备不支持的种类 → `unsupported_capability`，不下发任何命令。
- **队列**：同一设备最多排 8 条待发命令；满了对新命令返回 `queue_full`（不悄悄丢）。任何停止立即清空队列和当前波形。
- 设备守护持有自己独立的绝对上限（见 `device.schema.json` 的 `ready.limits`）；实际生效上限取**核心配置与 `ready.limits` 的较小值**（两者不一致时以更保守的那个为准）。默认值暂定也是 20 / 3000 / 700。
- 所有上限只从本机配置/设置来；模型输出、聊天文本、人格卡、记忆都改不了。

## 3. 谁能下设备命令

- 只有三种来源：模型意图（仅当 `active` 且 `control_owner=ai`）、手动命令（仅当 `active` 且 `control_owner=manual`）、停止（最高优先，任何状态任何来源）。
- 聊天在任何状态都可用（包括 `stopped`）；聊天永远只进入对话/模型，不通过关键词、反话判断或模型字段停止设备。聊天回合生成的设备意图只有在 `active` 且 `control_owner=ai` 时才进入设备仲裁；否则忽略并记录，绝不改状态、绝不下发。
- `manual.command` 在非 `active` 或非 `manual` 时返回 `not_manual_control`。
- **模型输出格式不合格**（不符合 model-output.schema.json）：这一回合的文字和设备意图整条不采用，返回 `invalid_model_output`。
- **模型输出格式合格、但某条意图的设备种类不支持**：只丢那一条并返回 `unsupported_capability`；`reply` 文字照常显示，其余合法意图照常按顺序进队。
- **手动接管**（`control.set{owner:"manual"}`，仅 `active`）：清掉当前待发队列（AI 没发完的意图、命令都不补发）；**正在执行的那条命令不受影响**，照常走到自己的 `duration_ms` 到期或收到停止；之后 AI 的设备意图不执行，聊天照常。
- **交还 AI**（`control.set{owner:"ai"}`，仅 `active`）只能由用户显式发；同样清掉手动模式留下的待发队列，不补发；不自动回切。
- `control.set` 在非 `active` 时返回 `not_active`；**设置成与当前 `control_owner` 相同的值视为无操作（no-op）**：不报错、不改状态、不清队列；只有真正发生 `ai ↔ manual` 切换才清空待发队列（不含正在执行的那条）。
- **AI 持续意图（`hold_ai_intents`，应用层 M5 启用；核心默认关闭）**：仅在 `active` 且 `control_owner=ai` 时，`turn.reply` 中合法且 `level > 0` 的意图写入 `held_intents[kind]`，同一 `kind` 的新意图覆盖旧值；`level = 0` 明确清除该 `kind` 的持续意图。**模型某一回合没有重发某个模式，不等于关闭它**：该模式按键位继续保持。待发队列为空且通道到期/接近到期时，`timer.tick` 按 `held_intents` 续发，续发 `duration_ms` 取 `max_command_ms`，同样受 700ms 节拍和一次 tick 最多发一条的约束。停止、手动接管（`control.set` 切换 owner）、设备掉线或离开 `active` 都会清空 `held_intents`；停止后不会自动续发。

## 4. 停止

**任何一路停止都立即执行：**

1. 置 `state=stopped`，`stop={reason, at, manual_resume_required:true}`，`control_owner=null`，`session=null`。
2. 清空待发命令队列和当前波形。
3. 通知设备守护把全部通道归零（`stop_all`）；不管前面有什么命令在路上，最后结果必须是 0。
4. 写一条审计：`{reason, at}`。
5. **不打断对话**：已经显示的消息保留，继续聊天可用；但之后模型给的设备意图一律不执行，直到用户手动恢复并重新开始。
6. 恢复必须由用户显式 `session.resume`；模型/对话/计时器都不能让状态离开 `stopped`。

**来源（reason）与入口：**

| reason | 入口 | 说明 |
|---|---|---|
| `button` | 界面 `stop.request{source:"button"}` | 用户手动停止入口：页面上的常驻停止按钮。关闭/刷新页面、语音、热键、聊天内容都不会停止设备 |
| `session_cap` | 核心活跃计时达到 `session_cap_ms` | 连续活跃使用到点（默认 20 分钟）自动停机；只累计设备实际输出时间，聊天/待机不计时，空闲 120 秒归零；停机后必须手动恢复 |
| `watchdog` | 设备守护心跳超时 | 硬件保护：设备守护自行归零并上报 `stopped{reason:"watchdog"}`；核心收到后进 `stopped` |
| `device_lost` | 设备掉线/适配器失联 | 硬件保护：`active`/`cooldown` 时进 `stopped`；`connected` 时进 `idle`；`idle`/`stopped` 时只更新在线标志、状态不变；`stopped` 后重连不会自动离开 `stopped` |
| `system` | 本机内部错误/关闭（核心内部事件 `stop.system`） | 兜底：正常关闭或异常退出时归零设备；不来自聊天、模型或界面 |

**已移除的旧入口**：`hotkey`、`model`、`word`、`ui_lost`、运行时的 `cooldown` 不再产生核心停止，也不再出现在 core/protocol/device stop_all 的原因枚举中。`session_cap` 已恢复为有效自动停机原因（由核心活跃计时或旧 `timer.session_cap` 事件产生）。旧数据中若出现其他历史原因，读取时按 `system` 兜底；设备守护正常关闭时仍可能在自身出站消息里报 `shutdown`，它不是核心停止原因。

**优先级**：同一时刻有停止和其他事件，先处理停止。停止是幂等的：已经在 `stopped` 再来一次保持 `stopped`，原 `stop.reason` 与 `stop.at` 都不改，但每次新的停止请求仍要确保设备归零，并按本次来源追加一条审计。

## 5. 心跳与看门狗

- **核心 ↔ 设备守护**：核心每 500 毫秒发 `heartbeat`。设备守护维护租约：达到 `watchdog_ms`（默认 2000；即连续 2000 毫秒没收到心跳，≥ 即触发）没收到心跳 → 立刻把所有通道归零、`armed=false`、上报 `stopped{reason:"watchdog"}`。触发看门狗后，必须收到新的 `heartbeat` 才允许重新 `arm`。
- **界面 ↔ 核心**：浏览器页面定时发 `ping`（建议 1 秒一次）；核心回 `pong`。界面连接断开只更新连接状态，不再停止设备、不再改变会话状态。
- 设备掉线时，设备守护立刻归零全部输出并上报 `device.state{connected:false}`；核心按 `device_lost` 处理。

## 6. 命令节奏（确定的行为，便于验收）

- 模型回合的意图或手动命令逐条过闸：先按上限钳制，再按设备能力检查；支持的进待发队列，不支持的按第 3 节处理。
- **首条命令立即下发**：一条命令进来时，如果待发队列为空，且距该设备上一条命令的下发时刻已经满 `min_interval_ms`（这台设备从未发过命令也算满），就在同一个事件处理里同步下发，不额外等一拍。`turn.reply` 里一次返回多条意图时，第一条合格且到点的按这条立即发，其余按下面规则排队；同回合后续命令即使此时节拍也已到点，也进入队列，等 `timer.tick` 再发。
- 同一设备**所有种类共用同一把 700 毫秒节拍**：起算点是上一条已下发命令的**下发时刻**，不是它结束的时刻。上一条还在生效时，到点的下一条命令直接覆盖/叠加它涉及的种类；不同种类之间也共用这把节拍。
- 没到点的命令留在待发队列；到达允许时刻（模拟环境里由 `timer.tick` 触发）才发下一条。**每一次 `timer.tick` 最多只发一条待发命令**（发的是队首），发完这一条即停止，不把队列里同时到点的其他命令一起发掉。
- **节拍以实际下发时刻为基点**：某条待发命令被发出后，下一条的 700 毫秒从这条的**实际下发时刻**重新起算；因时钟跳跃导致的"逾期"不补发、不一次性排空、不按原计划到点时刻追算。例如间隔 700ms，待发两条，直到 t=5000 才来第一个 `timer.tick`：该 tick 只发第一条（基点变为 5000），下一条要到 t=5700 的 tick 才发。
- 待发队列只算"还没下发的命令"，**不算正在执行的那条**，上限 8 条；满了以后新到的命令逐条返回 `queue_full`（不丢已排队的，也不整批作废）。
- 一条命令下发后 `duration_ms` 到期，该通道自动归零（若期间没有同通道新命令覆盖）。模拟环境里由 `timer.tick` 处理到期：**先归零已到期的，再按上面规则最多发放一条到点的待发命令**。
- `level=0` 是合法命令（把该通道关掉），按普通命令处理：同样占用节拍/推进上一条下发时刻、可进入待发队列、下发后更新 `last_command`（level 为 0）；它不是"什么都不做"的 no-op。
- **计时事件**：`watchdog.timeout` 只在达到 `watchdog_ms` 时发出；核心在每次 `timer.tick` 按设备实际输出区间累计活跃时长，达到 `session_cap_ms` 时自动停机；`timer.session_cap` 保留为旧剧本/宿主动作兼容事件，active 时同样停机。`timer.cooldown_end` 只为初始/旧数据里的 `cooldown` 态服务。提前/未达阈值的事件属于非法剧本，其含义不在本契约内。
- 任何停止立即清空队列与当前输出，之后不补发。

## 7. 并发与持久化

- 同一会话的全部状态变更由核心串行处理（一个事件队列），不允许并发写状态。
- **同一时刻停止优先（M3 开场硬性要求）**：同一时间戳有停止和其他事件时先处理停止（见第 4 节优先级）。事件队列/批处理入口必须保证这一点（同一 `ts` 的停止类事件先于其他事件生效）；按到达顺序逐条调用 `handle_event` 不满足该要求。M2 的 `SessionMachine` 是单事件同步状态机，不含时间戳排序。
- 状态变更写一条 `session_events`；每次停止另写 `audit_log`。
- 重启后状态机先 `idle` 起步（设备需重连）；历史对话/设置/人设仍在；不自动恢复上次的 `active`。
- **停机安全态跨重启有效（M3 应用层持久化约定）**：应用持久化运行态（`state`/`stop`/`cooldown_until`）。重启且设备重连完成后：上次 `stopped` 保持 `stopped`（原 `stop.reason`/`stop.at` 不变，需手动恢复）；正常运行时不会写入新的 `cooldown` 态，只有旧版本遗留的 `cooldown_until` 记录仍按兼容规则等待到点；上次 `active` 的异常退出一律补一次 `stop.system` 并补记审计/事件；正常关闭时 `active` 必须先执行 `stop.system` 把设备归零。
- 每次 `session.start` 生成包含进程实例的唯一会话 id；已结束的历史会话记录不可被新会话改写或复用。
