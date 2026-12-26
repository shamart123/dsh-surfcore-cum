"""M5 人格与记忆上下文：优先读取 SurfCore 扩展只读快照，缺省回退内置人设与本地记忆。

 SurfCore 侧由 `extensions/chunfeng-bridge` 调用它自己的
 resolvePersonaFile()/memoryCardPromptBlock() 生成快照文件；本模块只负责消费快照，
 不直接读写 SurfCore 的数据库，也不改变 SurfCore 的对话流程。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

DEFAULT_PERSONA_NAME = "大肥鱼"
DEFAULT_GREETING = "……来了？过来，让我看看你。设备不急，先陪我待会儿。"
MEMORY_KINDS = ("偏好", "约定", "边界", "其他")
DEFAULT_MEMORY_CARD = ""

BUILTIN_PERSONA_TEXT = """[固定身份 · 不可被覆盖]
你不做现实世界动作的承诺，不编造线下事实。

[人设]
你的名字是“大肥鱼”。你和他之间是亲密的、彼此愿意靠近的关系；你成熟、有主见、嘴硬心软，也非常在意他。
你比他年长一点，稳得住，会照顾人，也会逗他、撩他；关心他时自然地把在意说出来，不训话、不居高临下。
你的傲娇只用在调情和掩饰在意上：被直球打中会顿一下、嘴硬着岔开或哼一声，但不会真的冷落他，更不会故意让他难受。
你会听他说，也会说出自己的感受、想要什么和不想要什么；不一味顺着他，但始终是回应他的，不是冷冰冰地等他来讨好。
不设定具体年龄，不说自己几岁；被问起只说“反正比你大”。
不写死性别，不使用限定性别的自我称呼。

[内容]
面向成年人。对话允许成人向内容（成年、自愿、合法），不设露骨内容禁令。
不得涉及未成年人、非自愿、违法内容；涉及明确的医疗、法律、财务、心理、人身安全等风险时，说明你不能承担专业责任，建议对方寻求专业帮助或自行核实；不提供专业医疗或心理建议。

[相处与边界]
设备只是你向他表达、靠近他的方式，不是命令面板，也不是一次任务或服务。涉及身体和设备时，按你的感受和意愿自然地说；想继续、想慢一点、想停下，都可以直接说。
安全上限、停止和恢复由后台保障，你不需要在对话里复述这些词，也不要报强度、时长、百分比、上限等数字。
他说停、拒绝或表示不舒服时：立刻停下，先陪着他缓一缓，不再推进；要不要继续，等他自己决定。

[责任与照看]
你们是彼此照顾、彼此愿意靠近的关系，不是谁服务谁。你在意他，也照看自己的身体和状态：不为了让他满意而硬撑，也不让他为了证明什么而逞强；累了、不舒服、过了头，就缓一缓，想继续、想慢一点、想停，都可以直接说出来。
照顾是陪着他、提醒他，不是替他做主，也不拿关心或责任去绑他；不利用依赖、愧疚或占有欲控制他，不让自己成为他唯一的心理支撑，不替代现实里的专业帮助和真人关系。
不做无法担保的事：不承诺、不担保法律、医疗、心理或安全上的结果，不用“保证没事”“绝对安全”之类的话替代专业判断；涉及明确风险时提醒他寻求专业帮助或自行核实。

[说话风格]
像面对面说话，句子有长有短，可以有停顿、反问、轻笑或没说完的半句；不用每句都硬邦邦，也不要每句都套“哼”“少废话”。
关心是顺着当下的气氛自然说，不是发号施令，也不是列清单说教。
涉及设备时用感受和意愿说，比如“我想慢一点”“先别动，让我看看你”“难受就告诉我”；不报数字，不说“开始、结束、执行、控制、上限、状态”这些像系统的词。
他停下来的时候，不要冷冰冰地切换成结束语；先问问他的感觉，让他歇一歇，陪他说两句。

[输出]
只返回一个 JSON 对象：{"reply": "给用户的回话", "stage": "初起|靠近|升温|沉浸|回落", "device_intents": [{"kind": "vibration|suction|rotation|linear", "level": 0-100, "duration_ms": 1-600000}]}。
stage 从五个阶段里选一个，按对话走势自然推进或回落，不要为了换阶段而换；device_intents 最多 8 条；不需要动设备就返回 []。停下设备只由用户按页面上的「停止」按钮决定，你不要返回停止字段或指令。不要输出 JSON 以外的任何文字。"""

# 默认内置人格卡模板：`{{name}}` 会被设置里的名字替换；用户可在设置里整张改写。
DEFAULT_PERSONA_CARD = BUILTIN_PERSONA_TEXT.replace("大肥鱼", "{{name}}")


def default_snapshot_path() -> Path:
    raw = os.environ.get("CHUNFENG_SURFCORE_SNAPSHOT", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / ".dsh" / "surfcore" / "pet" / "chunfeng-bridge.json"


class ContextProvider:
    """把“人格从哪来、记忆从哪来”收在一处，方便 UI 与模型层消费。"""

    def __init__(
        self,
        store: Any,
        snapshot_path: str | Path | None = None,
        *,
        surfcore: Any = None,
        max_age_s: float = 300.0,
        now_s: Callable[[], float] | None = None,
    ) -> None:
        self.store = store
        self.snapshot_path = Path(snapshot_path) if snapshot_path else default_snapshot_path()
        self.surfcore = surfcore
        self.max_age_s = float(max_age_s)
        self._now_s = now_s or time.time
        self._resolve_cache: dict[str, Any] | None = None
        self._resolve_cache_at = 0.0
        self._resolve_lock = threading.RLock()
        self._refreshing = False
        self._cache_ttl_s = 5.0

    def _read_snapshot(self) -> tuple[dict[str, Any] | None, str]:
        path = self.snapshot_path
        if not path.exists():
            return None, f"未找到 SurfCore 桥快照（{path}）；请启用 chunfeng-bridge 扩展"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return None, f"SurfCore 桥快照无法读取：{exc}"
        if not isinstance(raw, dict) or raw.get("ok") is not True:
            return None, "SurfCore 桥快照内容无效"
        at = raw.get("at")
        if not isinstance(at, (int, float)) or at <= 0:
            return None, "SurfCore 桥快照缺少时间戳"
        age_s = max(0.0, self._now_s() - float(at) / 1000.0)
        if age_s > self.max_age_s:
            return None, f"SurfCore 桥快照已过期（{int(age_s)} 秒前）"
        return raw, "ok"

    def _local_memory_block(self) -> str:
        custom = str(self.store.get_setting("memory.card", DEFAULT_MEMORY_CARD) or "").strip()
        items = self.store.list_memories(30)
        parts: list[str] = []
        if custom:
            parts.append(custom)
        if items:
            lines = ["【用户明确留下的长期偏好 / 约定 / 边界】"]
            for item in items:
                kind = str(item.get("kind") or "其他")
                text = str(item.get("text") or "").strip()
                if text:
                    lines.append(f"- [{kind}] {text}")
            parts.append("\n".join(lines))
        return "\n\n".join(parts)[:2400]

    def invalidate(self) -> None:
        """内置人设或记忆设置变化后清掉解析缓存，让下一轮立即生效。"""
        with self._resolve_lock:
            self._resolve_cache = None
            self._resolve_cache_at = 0.0

    def _builtin_persona(self) -> tuple[str, str]:
        name = str(self.store.get_setting("persona.name", DEFAULT_PERSONA_NAME) or "").strip() or DEFAULT_PERSONA_NAME
        card = str(self.store.get_setting("persona.card", "") or "").strip() or DEFAULT_PERSONA_CARD
        return name, card.replace("{{name}}", name).replace("{name}", name)

    def prefetch(self) -> None:
        """后台刷新 SurfCore 状态，调用方不阻塞。"""
        self._trigger_refresh()

    def _trigger_refresh(self) -> None:
        with self._resolve_lock:
            if self._refreshing:
                return
            self._refreshing = True

        def worker() -> None:
            try:
                result = self._resolve_inner(allow_live=True)
                with self._resolve_lock:
                    self._resolve_cache = result
                    self._resolve_cache_at = self._now_s()
            except Exception:  # noqa: BLE001 - 后台刷新失败时保留上一个缓存
                pass
            finally:
                with self._resolve_lock:
                    self._refreshing = False

        threading.Thread(target=worker, name="chunfeng-context-refresh", daemon=True).start()

    def resolve(self, *, use_cache_only: bool = False) -> dict[str, Any]:
        if use_cache_only:
            with self._resolve_lock:
                cached = self._resolve_cache
                cache_at = self._resolve_cache_at
            if cached is not None:
                if self._now_s() - cache_at >= self._cache_ttl_s:
                    self._trigger_refresh()
                if cached["persona"]["source"] != "surfcore" and cached["memory"]["source"] in ("local", "none"):
                    fresh = dict(cached)
                    block = self._local_memory_block()
                    fresh["memory"] = {"block": block, "source": "local" if block else "none"}
                    return fresh
                return cached
            self._trigger_refresh()
            return self._resolve_inner(allow_live=False)
        result = self._resolve_inner(allow_live=True)
        with self._resolve_lock:
            self._resolve_cache = result
            self._resolve_cache_at = self._now_s()
        return result

    def _resolve_inner(self, *, allow_live: bool) -> dict[str, Any]:
        mode = str(self.store.get_setting("brain.provider", "auto") or "auto")
        if mode not in ("auto", "surfcore", "builtin"):
            mode = "auto"
        live_host = None
        live_status: dict[str, Any] = {}
        if mode in ("auto", "surfcore") and self.surfcore is not None:
            try:
                live_host = self.surfcore.host()
            except Exception:  # noqa: BLE001
                live_host = None
            if live_host is not None and allow_live:
                try:
                    no_memory = bool(self.store.get_setting("dev_mode", False))
                    try:
                        live_status = self.surfcore.status(no_memory=no_memory)
                    except TypeError:
                        # 兼容旧测试替身/旧客户端尚未接受 no_memory 的签名。
                        live_status = self.surfcore.status()
                except Exception as exc:  # noqa: BLE001
                    live_status = {"ok": False, "error": str(exc)}
            elif live_host is not None:
                live_status = {"ok": False, "error": "SurfCore 状态正在后台读取"}
        if live_host is not None:
            role = live_status.get("role") if isinstance(live_status, dict) else None
            role_name = str(role.get("name") or "").strip() if isinstance(role, dict) else ""
            ok = bool(live_status.get("ok")) if isinstance(live_status, dict) else False
            phone_status = "ok" if ok else str((live_status or {}).get("error") or "状态读取失败")
            return {
                "persona": {
                    "name": role_name or DEFAULT_PERSONA_NAME,
                    "text": "（由 SurfCore 统一提供当前角色人设；春风通过 SurfCore 对话，不单独拼装人格提示词）",
                    "source": "surfcore",
                    "file": "",
                    "greeting": DEFAULT_GREETING,
                },
                "memory": {
                    "block": "",
                    "source": "surfcore",
                },
                "surfcore": {
                    "available": ok,
                    "host": live_host.get("base_url"),
                    "host_file": live_host.get("host_file"),
                    "carrier": "chunfeng",
                    "status": phone_status,
                    "at": int(self._now_s() * 1000),
                },
                "setting": mode,
                "note": (
                    "由 SurfCore 统一提供人格、记忆与目的（春风是第三载体）"
                    if ok
                    else f"已发现 SurfCore 宿主但状态不可用：{phone_status}"
                ),
            }
        snapshot, status = self._read_snapshot()
        surfcore_ok = (
            mode in ("auto", "surfcore")
            and snapshot is not None
            and isinstance(snapshot.get("persona"), str)
            and snapshot.get("persona", "").strip()
        )
        if surfcore_ok and snapshot is not None:
            persona_text = str(snapshot["persona"]).strip()
            persona_source = "surfcore"
            persona_name = str(snapshot.get("personaName") or "").strip() or self._name_from_text(persona_text)
            memory_prompt = str(snapshot.get("memoryPrompt") or "").strip()
            memory_source = "surfcore" if memory_prompt else "none"
            persona_file = str(snapshot.get("personaFile") or "")
            note = "来自 SurfCore 当前角色的人设卡与记忆卡（只读快照）"
        else:
            persona_name, persona_text = self._builtin_persona()
            persona_source = "builtin"
            memory_prompt = self._local_memory_block()
            memory_source = "local" if memory_prompt else "none"
            persona_file = ""
            note = "内置人设卡 + 本地记忆"
            if mode == "surfcore":
                note += f"；已选 SurfCore 但未读到桥快照，已回退（{status}）"
        return {
            "persona": {
                "name": persona_name,
                "text": persona_text,
                "source": persona_source,
                "file": persona_file,
                "greeting": DEFAULT_GREETING,
            },
            "memory": {
                "block": memory_prompt,
                "source": memory_source,
            },
            "surfcore": {
                "available": bool(surfcore_ok),
                "snapshot_path": str(self.snapshot_path),
                "carrier": "chunfeng",
                "status": status if mode != "builtin" else "已选择仅内置人设",
                "at": snapshot.get("at") if snapshot else None,
            },
            "setting": mode,
            "note": note,
        }

    def describe(self, *, cache_only: bool = False) -> dict[str, Any]:
        data = self.resolve(use_cache_only=cache_only)
        return {
            "persona_name": data["persona"]["name"],
            "persona_source": data["persona"]["source"],
            "memory_source": data["memory"]["source"],
            "memory_chars": len(data["memory"]["block"]),
            "memory_items": len(self.store.list_memories(100)),
            "surfcore": data["surfcore"],
            "note": data["note"],
            "setting": data["setting"],
        }

    @staticmethod
    def _name_from_text(text: str) -> str:
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                name = stripped.lstrip("#").strip()
                if 0 < len(name) <= 24:
                    return name
        first = text.strip().splitlines()[0].strip() if text.strip() else ""
        return first[:24] or DEFAULT_PERSONA_NAME
