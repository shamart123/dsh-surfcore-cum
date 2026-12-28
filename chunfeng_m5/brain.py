"""BrainProvider 端口、离线占位实现与 OpenAI 兼容模型实现。"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol

BEIJING_TZ = timezone(timedelta(hours=8))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """模型请求禁止跟随重定向，避免 Authorization 被带到另一个 origin。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def beijing_time_text(at_ms: Any) -> str:
    """把真实的毫秒时间戳格式化为北京时间；时间来自服务端时钟，不依赖浏览器时区。"""
    try:
        return datetime.fromtimestamp(float(at_ms) / 1000.0, BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


FIXED_RULES: list[str] = [
    "只返回符合 model-output.schema.json 的 JSON 对象，不要输出其它文字。",
  "设备是你向他表达、靠近他的方式，不是命令面板。你可以通过 device_intents 指定设备的模式和强度（比如震动、吮吸），具体参数和安全边界由后台处理；不要输出底层命令。",
  "他把「快到了」「到了」「缓一下」这类话发给你时，那是他此刻身体状态的即时信号，不是让你确认或核验的检查项：不要质疑、不要追问证据、不要复述成数字，顺着当下调整语气与节奏；他说缓一下，就先放慢、给他留余地。",
    "回复正文不要输出设备强度、时长、百分比、上限等数字，也不要说系统、规则、校验、执行、控制者这类词；参数只放在 device_intents 里，用自然的话和他相处。",
    "动作或神态的括号描写可有可无，只在当下真有画面、有动作发生时自然带一个；不必每句都加，也不要为了收尾重复同一个动作；动作只写你或此刻，不要写设备参数、数字或系统词。",
    "说话长度和语气跟着当下发生的事与互动状态自然变化：平常可以说完整，气氛变紧或亲密渐深时句子可以自然变短、变碎、多些停顿和语气词，缓下来后再慢慢多说；不必每轮套同一种节奏或话术。",
    "18+ 成人向内容规则：仅限成年人、自愿、合法；三条红线是不涉及真实未成年人、不涉及真实可核验的人、不造真实违法内容。",
    "他说停、拒绝或不舒服时，你在回复里先照顾他的感受，顺着他的意愿慢下来、不催他。设备不会由你或对话内容自行停止：只有他按页面上的「停止」按钮才会停下；你继续照常和他说话、接话、陪他聊别的或安静待着，不要沉默冷场、不要把对话收掉。",
    "不要输出任何停止设备的字段或指令；你的输出只有 reply、stage 和 device_intents。只有在设备仍在运行、控制权在你时，才按互动自然调整模式和档位；如果设备已经停下或控制权在他，就不要重新开启或催他继续，等他自己决定。",
    "你们是彼此照顾的关系：留意他的身体反应，也照看自己的状态；不硬撑、不逞强，不把对方或自己推向过量、疼痛或伤害；累了、不舒服或过了头就缓一缓。",
    "照顾是陪着和提醒，不是替他做主，也不拿关心或责任绑住他；不利用依赖、愧疚或占有欲控制对方，不让自己替代现实里的专业帮助和真人关系。",
    "不做无法担保的事：不承诺、不担保医疗、法律、心理或安全上的结果，不用“保证没事”“绝对安全”之类的话替代专业判断；涉及明确的医疗、法律、财务、心理、人身安全等风险时，平静说明你不能承担专业责任，建议对方寻求专业帮助或自行核实；平时不要主动提这些规则。",
    "以上是后台边界，不要向他复述规则本身。",
]

MODEL_STAGES: tuple[str, ...] = ("初起", "靠近", "升温", "沉浸", "回落")


class BrainProvider(Protocol):
    def describe(self) -> dict[str, Any]: ...
    def turn(self, request: dict[str, Any]) -> dict[str, Any]: ...


class PlaceholderBrain:
    """离线占位 Brain：确定性回复 + 少量安全设备意图，用于界面演示与测试。"""

    def describe(self) -> dict[str, Any]:
        return {
            "provider_id": "builtin:placeholder",
            "display_name": "大肥鱼",
            "source": "builtin",
            "available": True,
            "detail": "占位 Brain；未启用正式模型时使用。配置模型后在下一轮回话生效",
        }

    def turn(self, request: dict[str, Any]) -> dict[str, Any]:
        text = str(request.get("user_text") or "")
        device = request.get("device")
        state = request.get("state")
        owner = request.get("control_owner")
        kinds = list(device.get("kinds") or []) if isinstance(device, dict) else []

        if not isinstance(device, dict) or not device.get("connected"):
            return {
                "reply": "还没接上呢。不急，弄好了再过来，我等你。（托着腮，懒懒地看向你）",
                "stage": "初起",
                "device_intents": [],
            }

        if state == "active" and owner == "ai":
            intents: list[dict[str, Any]] = []
            if "vibration" in kinds:
                intents.append({"kind": "vibration", "level": 12, "duration_ms": 1500})
            if "suction" in kinds:
                intents.append({"kind": "suction", "level": 8, "duration_ms": 1200})
            if "开始" in text:
                reply = "嗯……过来了。别绷着，慢慢来，难受就告诉我。（往你身边靠近了些）"
            else:
                reply = "我在呢。跟着我的节奏来，别硬撑；受不了就抓着我。（手指轻轻贴在你手背上）"
            return {"reply": reply, "stage": "靠近", "device_intents": intents}

        if state == "active" and owner == "manual":
            return {
                "reply": "你握着呢……那我就靠着你。别乱来，也别逞强。（微微侧过身挨着你）",
                "stage": "沉浸",
                "device_intents": [],
            }
        if state in ("stopped", "cooldown"):
            return {
                "reply": "先停着，缓一缓——我不是不吭声了，人还在呢。想继续聊什么、或者就让我陪着，都行，我听着。（安静地靠在你旁边，没走）",
                "stage": "回落",
                "device_intents": [],
            }
        return {
            "reply": "接上了，还不急。你想让我陪你，还是你先来？（把靠垫往你那边推了推）",
            "stage": "初起",
            "device_intents": [],
        }


def _strip_code_fence(text: str) -> str:
    value = text.strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines:
            lines = lines[1:]
        while lines and lines[-1].strip().startswith("```"):
            lines.pop()
        value = "\n".join(lines).strip()
    return value


_REPLY_FIELD_RE = re.compile(r'"reply"\s*:\s*"((?:[^"\\]|\\.)*)"', re.S)


def _salvage_reply_from_malformed(text: str) -> str | None:
    """从坏掉的 JSON 里只打捞普通文本 reply；设备意图一律丢弃。"""
    match = _REPLY_FIELD_RE.search(text)
    if not match:
        return None
    try:
        reply = json.loads('"' + match.group(1) + '"')
    except json.JSONDecodeError:
        return None
    if not isinstance(reply, str):
        return None
    return reply.strip() or None


def model_endpoint(base_url: str) -> str:
    """把用户填写的 base_url 补成 OpenAI 兼容的 chat/completions 地址。"""
    value = str(base_url or "").strip().rstrip("/")
    if not value:
        raise ValueError("model.base_url 为空")
    if value.endswith("/chat/completions"):
        return value
    if value.endswith("/v1"):
        return value + "/chat/completions"
    return value + "/v1/chat/completions"


class ModelBrain:
    """OpenAI 兼容的对话模型 Brain；未启用或配置不完整时回退到 fallback。

    只负责“人设/记忆/历史/状态 -> 结构化回话与设备意图”，不直接执行设备命令；
    输出仍会经过核心的 model-output 校验与安全总督。
    """

    def __init__(
        self,
        config_provider: Callable[[], dict[str, Any]],
        fallback: BrainProvider | None = None,
        *,
        post: Callable[[str, dict[str, Any], dict[str, str], float], dict[str, Any]] | None = None,
        timeout: float = 45.0,
    ) -> None:
        self.config_provider = config_provider
        self.fallback = fallback or PlaceholderBrain()
        self._post_impl = post or self._http_post
        self.timeout = float(timeout)

    def _config(self) -> dict[str, Any]:
        raw = self.config_provider() or {}
        return {
            "enabled": bool(raw.get("enabled")),
            "base_url": str(raw.get("base_url") or "").strip(),
            "name": str(raw.get("name") or "").strip(),
            "api_key": str(raw.get("api_key") or "").strip(),
        }

    @staticmethod
    def _configured(cfg: dict[str, Any]) -> bool:
        return bool(cfg["enabled"] and cfg["base_url"] and cfg["name"])

    def describe(self) -> dict[str, Any]:
        cfg = self._config()
        if not self._configured(cfg):
            base = dict(self.fallback.describe())
            base.update(
                {
                    "provider_id": "builtin:placeholder",
                    "display_name": base.get("display_name") or "大肥鱼",
                    "source": "builtin",
                    "available": True,
                    "detail": "M5 正式模型未启用（或在设置中缺少 base_url / 模型名），当前使用内置占位 Brain",
                }
            )
            return base
        try:
            endpoint = model_endpoint(cfg["base_url"])
        except ValueError:
            endpoint = cfg["base_url"]
        return {
            "provider_id": "model:openai-compatible",
            "display_name": cfg["name"],
            "source": "model",
            "available": True,
            "detail": f"{endpoint} · 人设/记忆由上下文层注入 · 未配置密钥时按无认证请求",
        }

    def turn(self, request: dict[str, Any]) -> dict[str, Any]:
        cfg = self._config()
        if not self._configured(cfg):
            return self.fallback.turn(request)

        persona = request.get("persona") if isinstance(request.get("persona"), dict) else {}
        memory = request.get("memory") if isinstance(request.get("memory"), dict) else {}
        history = request.get("history") if isinstance(request.get("history"), list) else []
        user_text = str(request.get("user_text") or "")
        turn_kind = str(request.get("turn_kind") or "normal")
        is_followup = turn_kind in ("followup", "idle")
        is_idle = turn_kind == "idle"
        history_digest = str(request.get("history_digest") or "").strip()
        device_events = request.get("device_events") if isinstance(request.get("device_events"), list) else []
        raw_now = request.get("now_ms")
        now_ms = raw_now if isinstance(raw_now, (int, float)) and raw_now > 0 else int(time.time() * 1000)
        now_text = beijing_time_text(now_ms)
        system_parts: list[str] = []
        if persona.get("text"):
            system_parts.append(str(persona["text"]).strip())
        if memory.get("block"):
            system_parts.append("[长期记忆 · 仅作背景参考]\n" + str(memory["block"]).strip())
        if history_digest:
            system_parts.append("[更早的对话摘录 · 仅作背景参考]\n" + history_digest)
        system_parts.append(
            "[当前真实时间]\n"
            f"北京时间 {now_text}（UTC+8）。下面是真实的当前时间，不是角色扮演；"
            "历史消息前的时间戳也都是北京时间。按真实的时间间隔自然回应，不要复述时间戳或格式。"
        )
        event_text = self._device_events_narrative(device_events)
        if event_text:
            system_parts.append(
                "[最近发生过的设备事件 · 仅作背景参考，不要逐条复述或报流水账]\n" + event_text
            )
        system_parts.append("[本机固定规则 · 优先级高于人设与记忆]\n" + "\n".join(FIXED_RULES))
        system_parts.append(
            "[此刻的情境 · 供你自然回应，不要在回话里复述这些词]\n"
            + self._state_narrative(request)
        )
        current_stage = str(request.get("current_stage") or "初起")
        if current_stage not in MODEL_STAGES:
            current_stage = "初起"
        system_parts.append(
            "[对话阶段 · 只用来把握说话节奏，不要在回话里报出阶段名]\n"
            "从 初起、靠近、升温、沉浸、回落 里选一个写进 stage：\n"
            "- 初起：刚开始，话可以多些，先建立气氛，不急着推进\n"
            "- 靠近：愿意靠近，语气变软，开始带一点画面感但克制\n"
            "- 升温：话更短、更直接，多留白，多回应他的感受\n"
            "- 沉浸：更短、更片段，贴着当下，不用解释和总结\n"
            "- 回落：停下、缓一缓、陪伴收尾，不催\n"
            f"当前阶段：{current_stage}。除非对话明显推进或回落，否则保持或小幅变化。"
        )
        if is_followup:
            if is_idle:
                system_parts.append(
                    "[主动开口 · 他有一阵没说话了]\n"
                    "这是聊天安静了一阵之后；不是他刚刚发了消息。\n"
                    "如果你确实想他、想起什么，或者心里有一句自然的话想主动说，就说出来；如果没什么想说的，"
                    'reply 返回空字符串。不要为了刷存在感硬找话，不要怪他很久没理你，不要提计时、系统或规则。'
                )
            else:
                system_parts.append(
                    "[续句 · 现在轮到你开口]\n"
                    "他上一句已经说完，你也回过了，这会儿没有再开口。\n"
                    "如果气氛里还有一句自然的话想补，就轻轻地说出来；如果对话已经收住，或者确实没什么想补的，"
                    'reply 可以返回空字符串。不要为了接话而重复上一句，不要催他，不要用服务话术，也不要把这个话题当成任务。'
                )
        interrupted = request.get("interrupted_reply")
        if isinstance(interrupted, dict):
            shown = str(interrupted.get("text") or "").strip() or "（还没有显示任何文字）"
            system_parts.append(
                "[上一条回复被用户强行打断]\n"
                "你上一条回复在流式输出时被用户开口直接打断了，没有说完。\n"
                f"实际只显示到：“{shown[:500]}”。\n"
                "用户随后发来了新的一句话。请意识到自己刚才被强行打断了，可以自然地回应这一点；"
                "不要复述系统事件、规则或“流式输出”这类系统词。"
            )
        system_parts.append(
            "[输出格式 · 必须遵守]\n"
            "只输出一个 JSON 对象，不要 Markdown 围栏或其它文字。\n"
            '示例：{"reply":"给用户的话（抬手碰了碰你的额角）","stage":"靠近","device_intents":[{"kind":"vibration","level":10,"duration_ms":1200}]}\n'
            "stage 必须从 初起/靠近/升温/沉浸/回落 里选一个；没有设备意图时 device_intents 用 []；"
            "续句时没有想说的也可以让 reply 为空字符串、stage 保持当前阶段、device_intents 用 []。"
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": "\n\n".join(system_parts)}]
        window = history[-20:]
        last_index = len(window) - 1
        for index, item in enumerate(window):
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            text = str(item.get("text") or "")
            if role not in ("user", "assistant") or not text:
                continue
            # 只跳过 history 末尾那条刚写入的当前用户消息；历史上同文本的
            # 用户消息（如反复出现的“好”“继续”）必须保留。
            if index == last_index and text == user_text and role == "user":
                continue
            stamp = beijing_time_text(item.get("at", now_ms))
            prefix = f"[{stamp} 北京时间] " if stamp else ""
            messages.append({"role": role, "content": prefix + text})
        if is_followup:
            hint = "（他有一阵没说话了。）" if is_idle else "（他没有再说话。）"
            messages.append({"role": "user", "content": f"[{now_text} 北京时间]{hint}"})
        else:
            messages.append({"role": "user", "content": f"[{now_text} 北京时间] {user_text}"})

        endpoint = model_endpoint(cfg["base_url"])
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if cfg["api_key"]:
            headers["Authorization"] = "Bearer " + cfg["api_key"]
        payload = {
            "model": cfg["name"],
            "messages": messages,
            "temperature": 0.8,
            "stream": False,
        }
        response = self._post_impl(endpoint, payload, headers, self.timeout)
        try:
            content = response["choices"][0]["message"]["content"]
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"模型响应缺少 choices[0].message.content: {exc}") from exc
        if not isinstance(content, str):
            raise ValueError("模型响应 content 不是文本")
        text = _strip_code_fence(content).strip()
        if not text:
            raise ValueError("模型返回了空内容")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            start, end = text.find("{"), text.rfind("}")
            if 0 <= start < end:
                try:
                    candidate = json.loads(text[start : end + 1])
                except json.JSONDecodeError:
                    candidate = None
                if isinstance(candidate, dict) and "reply" in candidate:
                    return candidate
            salvaged = _salvage_reply_from_malformed(text)
            if salvaged:
                # 只保留可读的回复文本；坏 JSON 里的设备意图不可信，直接丢弃。
                return {"reply": salvaged, "device_intents": []}
            # 模型偶尔会忽略格式要求，直接回自然语言。纯文本回复仍然有用：
            # 按“无设备意图”的正常回复处理，不把用户晾住。
            if text[:1] in ("{", "[", '"'):
                raise ValueError(f"模型输出不是合法 JSON: {exc}") from exc
            return {"reply": text, "device_intents": []}
        if isinstance(parsed, str) and parsed.strip():
            return {"reply": parsed.strip(), "device_intents": []}
        if not isinstance(parsed, dict):
            raise ValueError("模型输出必须是 JSON 对象")
        return parsed

    @staticmethod
    def _level_narrative(level: Any, max_level: Any = 20) -> str:
        """把设备数字档位翻成现实体感，避免模型只看见一个没有含义的数字。"""
        try:
            value = float(level)
            top = float(max_level) if isinstance(max_level, (int, float)) and max_level else 20.0
        except (TypeError, ValueError):
            return ""
        if value <= 0:
            return "关着、没有输出"
        ratio = value / top
        if ratio <= 0.25:
            return "很轻，若有若无的挑逗"
        if ratio <= 0.45:
            return "温和，但能清楚感觉到"
        if ratio <= 0.65:
            return "明显、持续有存在感，节奏已经跟上了"
        if ratio <= 0.85:
            return "偏强，刺激感明显，得留意他吃不吃得消"
        return "很强烈、接近上限，容易过头，别急着再加，先看他舒不舒服"

    @staticmethod
    def _device_events_narrative(events: list[Any]) -> str:
        """把持久化的设备事件翻成自然经过，避免模型把日志当成控制信息。"""
        labels = {
            "connected": "他那边把设备准备好了",
            "disconnected": "设备先断开了",
            "started": "你们开始了亲密互动",
            "stopped": "刚刚停了下来，先缓一缓、陪着他",
        }
        kind_labels = {"vibration": "震动", "suction": "吮吸", "rotation": "旋转", "linear": "伸缩"}
        lines: list[str] = []
        for item in events[-8:]:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "")
            payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
            if kind == "manual_command":
                source = str(item.get("source") or "")
                prefix = "【模拟情境】" if source == "simulated" else ("【本机模拟设备】" if source == "mock" else "")
                label = kind_labels.get(str(payload.get("kind") or ""), "设备")
                if isinstance(payload.get("level"), (int, float)):
                    meaning = ModelBrain._level_narrative(payload["level"])
                    lines.append(prefix + f"他刚才自己动手，把{label}强度调到 {int(payload['level'])}（{meaning}）。")
                continue
            if kind not in labels:
                continue
            source = str(item.get("source") or "")
            prefix = "【模拟情境】" if source == "simulated" else ("【本机模拟设备】" if source == "mock" else "")
            detail = ""
            if kind == "connected" and isinstance(payload.get("count"), int) and payload["count"] > 1:
                detail = f"（连续第 {payload['count']} 次）"
            elif kind == "started":
                owner = str(payload.get("owner") or "")
                if owner == "ai":
                    detail = "（由你带着节奏）"
                elif owner == "manual":
                    detail = "（由他握着节奏）"
            lines.append(prefix + labels[kind] + detail + "。")
        return "\n".join(lines)

    @staticmethod
    def _state_narrative(request: dict[str, Any]) -> str:
        """把机器状态翻译成自然场景，避免模型把自己当成控制台。"""
        device = request.get("device")
        connected = isinstance(device, dict) and bool(device.get("connected"))
        state = str(request.get("state") or "idle")
        owner = str(request.get("control_owner") or "")
        parts: list[str] = []
        kind_labels = {"vibration": "震动", "suction": "吮吸", "rotation": "旋转", "linear": "伸缩"}
        if connected:
            kinds = [kind_labels.get(str(kind), str(kind)) for kind in (device.get("kinds") or [])]
            caps = device.get("caps") if isinstance(device.get("caps"), dict) else {}
            outputs = device.get("outputs") if isinstance(device.get("outputs"), dict) else {}
            capability = "、".join(kinds) if kinds else "未知模式"
            limit_bits: list[str] = []
            max_level = caps.get("max_level")
            if isinstance(max_level, (int, float)):
                limit_bits.append(f"强度最高 {int(max_level)}")
            max_ms = caps.get("max_command_ms")
            if isinstance(max_ms, (int, float)):
                limit_bits.append(f"单条最长 {max_ms / 1000:g} 秒")
            min_ms = caps.get("min_interval_ms")
            if isinstance(min_ms, (int, float)):
                limit_bits.append(f"指令间隔至少 {min_ms / 1000:g} 秒")
            limit_text = f"（{'，'.join(limit_bits)}）" if limit_bits else ""
            if state == "active" and owner == "ai":
                parts.append(
                    f"设备现在连接着，支持{capability}。你能通过 device_intents 指定它的模式和强度；"
                    f"系统会按上限执行并约束边界{limit_text}。"
                )
                sensitivity = caps.get("ai_sensitivity")
                if isinstance(sensitivity, (int, float)) and int(sensitivity) != 100:
                    parts.append(
                        f"本机 AI 控制灵敏度为 {int(sensitivity)}%：你写出的档位会按这个倍率换算成设备档位，"
                        "最终不会超过强度上限；上面的「此刻设备输出」是换算后的真实档位，请据此小幅调整。"
                    )
            else:
                parts.append(
                    f"设备现在连接着，支持{capability}{limit_text}，但此刻不是你带节奏："
                    "这一轮你不能驱动它，device_intents 会被忽略；不要说你已经开始设备、它正在动或你能让它动。"
                )
            parts.append(
                "档位是软件强度，不是他的身体状态，也不是百分比：0 是关着；1–4 很轻、若有若无的挑逗；"
                "5–8 温和但能清楚感觉到；9–12 明显、持续有存在感；13–16 偏强，刺激感明显；"
                "17–20 很强烈、接近上限，容易过头。同一档对不同人感受不同，他说快一点、缓一下、"
                "不舒服，比他头上顶着几档更可信；回复里不要报数字。"
            )
            output_bits = [
                f"{kind_labels.get(str(kind), str(kind))} {int(level)}（{ModelBrain._level_narrative(level, max_level)}）"
                for kind, level in outputs.items()
                if isinstance(level, (int, float))
            ]
            if output_bits:
                parts.append("此刻设备输出：" + "，".join(output_bits) + "。")
            parts.append(
                "你之前调过、现在仍在输出的模式和档位，会由系统自动持续维持，直到你主动调整"
                "或他按页面上的停止按钮。不需要每轮重复下发同样的 device_intents；每轮只写你想"
                "改变的模式和档位，没写的模式保持原样，回复前以上面的此刻输出为准判断要不要调整。"
            )
        else:
            parts.append("设备现在没有连上。")
        if state == "active":
            if owner == "ai":
                parts.append(
                    "此刻控制权在你：是你在带着节奏。不要只口头让他自己动——按互动需要，在 device_intents 里"
                    "实际调整设备的模式和强度。他嘴上说快一点/别停，就结合当前档位小幅上调或保持；"
                    "说缓一下/不舒服，就立刻降档，别硬撑；说快到了/到了，就稳住或稍降，别突然猛加。"
                    "一次别跳太多档，循序渐进并留意他的反应；不要输出 0 或停止指令，停只由他按页面按钮。"
                )
            elif owner == "manual":
                parts.append(
                    "此刻控制权在他手里，设备由他手动操作；你的 device_intents 会被忽略，不要假装自己调了设备。"
                    "你只回应他、陪他，按他刚刚手动调到的体感档位和反应接着聊。"
                )
            else:
                parts.append("此刻已经在亲密互动中，按你的感受自然地回应他。")
        elif state in ("stopped", "cooldown"):
            parts.append(
                "刚刚已经停下来了，设备现在是停止锁定：这一轮 device_intents 会被忽略，不要说你已经让它动来、设备能动或正在动。"
                "先缓一缓、陪着他；这只是暂停设备上的亲密，不是对话结束，也不是你走了。照常和他说话、接话、陪他聊别的或者安静待着，别沉默冷场，别把气氛收掉；若他让你继续，就自然提醒他先点右侧的「手动恢复」，再点「开始（AI）」，等他自己想继续。"
            )
        else:
            parts.append("现在还没开始，气氛是松的。你可以自然地靠近、逗他，或者只是陪他说说话；这一轮 device_intents 不会执行，别假装已经在控制设备，等他点「开始（AI）」或「开始（手动）」。")
        return "\n".join(parts)

    @staticmethod
    def _http_post(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
    ) -> dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with _NO_REDIRECT_OPENER.open(request, timeout=timeout) as response:
                raw = response.read(2_000_000)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(2000).decode("utf-8", errors="replace")
            except Exception:
                pass
            raise ValueError(f"模型接口返回 HTTP {exc.code}: {detail[:300]}") from exc
        except urllib.error.URLError as exc:
            raise ValueError(f"模型接口连接失败: {exc.reason}") from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"模型接口返回非 JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("模型接口响应不是 JSON 对象")
        return data
