"""SurfCore 第三载体：春风把人格 / 记忆 / 模型 / 目的统一交给 SurfCore。

发现方式复用 SurfCore pet-api 写下的 ~/.dsh/surfcore/pet/host.json
（baseUrl + api + token）。host.json 存在时，春风默认不再自己当第二大脑，
而是通过 pet-api /chat 让 SurfCore 回复；只有 SurfCore 不存在时才用本机内置模式。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from chunfeng_core.protocol import VOICE_CUES

DEFAULT_API = "/dsh-surfcore/pet-api"
DISABLED_HOST = Path(tempfile.gettempdir()) / "chunfeng-surfcore-disabled.json"
HOST_CONTRACT_VERSION = 1
MIN_PLUGIN_VERSION = (0, 8, 9)
SUPPORTED_PLUGIN_MAJOR_MINOR = (0, 8)


def salvage_raw_json_reply(text: str) -> str:
    """模型输出被截断/格式异常时，从半截结构化 JSON 里救出可读的 reply。"""
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw).strip()
    if not raw.startswith("{") or '"reply"' not in raw:
        return ""
    marker = raw.find('"reply"')
    colon = raw.find(":", marker + 7)
    if colon < 0:
        return ""
    i = colon + 1
    n = len(raw)
    while i < n and raw[i].isspace():
        i += 1
    if i >= n or raw[i] != '"':
        return ""
    i += 1
    out: list[str] = []
    while i < n:
        ch = raw[i]
        i += 1
        if ch == '"':
            return "".join(out).strip()
        if ch != "\\":
            out.append(ch)
            continue
        if i >= n:
            break
        esc = raw[i]
        i += 1
        if esc == "n":
            out.append("\n")
        elif esc == "r":
            out.append("\r")
        elif esc == "t":
            out.append("\t")
        elif esc == "b":
            out.append("\b")
        elif esc == "f":
            out.append("\f")
        elif esc == "u":
            hex4 = raw[i : i + 4]
            if len(hex4) == 4 and all(c in "0123456789abcdefABCDEF" for c in hex4):
                out.append(chr(int(hex4, 16)))
                i += 4
        else:
            out.append(esc)
    return "".join(out).strip()


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """SurfCore pet-api 的 token 只能发往 host.json 指定的那个 origin。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _parse_plugin_version(raw: Any) -> tuple[int, int, int] | None:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)", str(raw or "").strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


class SurfCoreError(RuntimeError):
    """SurfCore 明确被选用或调用失败时的错误（不静默切成第二套大脑）。"""


def default_host_path() -> Path:
    raw = os.environ.get("CHUNFENG_SURFCORE_HOST", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / ".dsh" / "surfcore" / "pet" / "host.json"


class SurfCoreClient:
    """只读 host.json + 调用本机 SurfCore pet-api 的最小 HTTP 客户端。"""

    def __init__(
        self,
        host_path: str | Path | None = None,
        *,
        timeout: float = 45.0,
        status_timeout: float = 1.5,
        status_ttl_s: float = 15.0,
        now_s: Callable[[], float] | None = None,
    ) -> None:
        if host_path is not None:
            resolved_host = Path(host_path)
        elif os.environ.get("CHUNFENG_SURFCORE_DISABLE") == "1":
            resolved_host = DISABLED_HOST
        else:
            resolved_host = default_host_path()
        self.host_path = resolved_host
        self.timeout = float(timeout)
        self.status_timeout = float(status_timeout)
        self.status_ttl_s = float(status_ttl_s)
        self._now_s = now_s or time.time
        self._status_cache: dict[str, Any] | None = None
        self._status_at = 0.0
        self._status_cache_no_memory: bool | None = None

    def resolve_host(self) -> tuple[dict[str, Any] | None, str]:
        """读取 host.json 并校验宿主协议/插件版本契约，返回 (host, 错误文案)。"""
        try:
            raw = json.loads(self.host_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, f"未发现或无法读取 SurfCore host.json（{self.host_path}）"
        if not isinstance(raw, dict):
            return None, "SurfCore host.json 格式无效（不是 JSON 对象）"
        base = str(raw.get("baseUrl") or "").strip().rstrip("/")
        token = str(raw.get("token") or "").strip()
        api = str(raw.get("api") or DEFAULT_API).strip() or DEFAULT_API
        if not base.startswith(("http://", "https://")) or not token:
            return None, "SurfCore host.json 不完整（缺少 baseUrl 或 token）"
        if not api.startswith("/"):
            api = "/" + api
        host_version = raw.get("version")
        if host_version != HOST_CONTRACT_VERSION:
            return None, (
                f"SurfCore 宿主协议版本不兼容（host.json version={host_version!r}，"
                f"春风支持 {HOST_CONTRACT_VERSION}）；请同步更新 SurfCore 与春风。"
            )
        plugin_raw = raw.get("pluginVersion")
        plugin_version = _parse_plugin_version(plugin_raw)
        if plugin_version is None:
            return None, (
                "SurfCore host.json 缺少可识别的 pluginVersion，无法确认插件兼容性；"
                "请更新 SurfCore 的 surfcore 插件后重启。"
            )
        if plugin_version < MIN_PLUGIN_VERSION:
            return None, (
                f"SurfCore 插件版本过旧（{plugin_raw}，至少需要 0.8.9）；"
                "请更新 SurfCore 的 surfcore 插件后重启。"
            )
        if plugin_version[:2] != SUPPORTED_PLUGIN_MAJOR_MINOR:
            return None, (
                f"SurfCore 插件版本超出已验证范围（{plugin_raw}，春风已验证 0.8.9–0.8.x）；"
                "请先确认接口兼容并更新春风，而不是让春风半死不活。"
            )
        return {
            "base_url": base,
            "api": api,
            "token": token,
            "host_file": str(self.host_path),
            "host_version": host_version,
            "plugin_version": str(plugin_raw),
        }, ""

    def host(self) -> dict[str, Any] | None:
        """读取 host.json；文件不存在 / 无效 / 不兼容时返回 None。"""
        host, _ = self.resolve_host()
        return host

    def _request(
        self,
        method: str,
        host: dict[str, Any],
        suffix: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float,
    ) -> dict[str, Any]:
        url = host["base_url"] + host["api"] + suffix
        headers = {"Accept": "application/json", "x-pet-token": host["token"]}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _NO_REDIRECT_OPENER.open(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                body = json.loads(exc.read().decode("utf-8", errors="replace"))
                detail = str(body.get("error") or "")
            except Exception:  # noqa: BLE001
                detail = str(exc)
            raise SurfCoreError(f"SurfCore 返回 HTTP {exc.code}：{detail}"[:300]) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SurfCoreError(f"无法连接 SurfCore（{url}）：{exc}"[:300]) from exc
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise SurfCoreError("SurfCore 返回的不是 JSON") from exc
        if not isinstance(body, dict):
            raise SurfCoreError("SurfCore 响应不是 JSON 对象")
        return body

    def status(self, *, fresh: bool = False, no_memory: bool = False) -> dict[str, Any]:
        """读取 SurfCore 当前角色与春风载体状态；失败时返回 ok=False，不抛错。"""
        now = self._now_s()
        no_memory = bool(no_memory)
        if (
            not fresh
            and self._status_cache is not None
            and now - self._status_at < self.status_ttl_s
            and self._status_cache_no_memory == no_memory
        ):
            return self._status_cache
        host, host_error = self.resolve_host()
        if not host:
            result = {"ok": False, "error": host_error}
        else:
            try:
                suffix = "/status?carrier=chunfeng"
                if no_memory:
                    suffix += "&no_memory=1"
                result = self._request(
                    "GET",
                    host,
                    suffix,
                    timeout=self.status_timeout,
                )
            except SurfCoreError as exc:
                result = {"ok": False, "error": str(exc)}
        self._status_cache = result
        self._status_at = now
        self._status_cache_no_memory = no_memory
        return result

    def set_no_memory(self, no_memory: bool) -> None:
        """把春风的 dev_mode 告知 SurfCore，用于阻断主动搭话/状态结算等旁路写记忆。"""
        host = self.host()
        if not host:
            raise SurfCoreError(f"未发现 SurfCore（{self.host_path}）")
        result = self._request(
            "POST",
            host,
            "/no-memory",
            {"carrier": "chunfeng", "noMemory": bool(no_memory)},
            timeout=self.status_timeout,
        )
        if result.get("ok") is not True:
            raise SurfCoreError(f"SurfCore no-memory 设置失败：{result.get('error') or '未知错误'}"[:300])

    def clear_history(self, carrier: str = "chunfeng", session_id: str = "") -> dict[str, Any]:
        """清空 SurfCore 中该载体的当前会话历史；记忆卡、人格不动。

        这是「清空当前对话」的一部分，失败不抛给界面；调用方仍会清空本地消息。
        """
        host = self.host()
        if not host:
            return {"ok": False, "error": "未发现 SurfCore"}
        try:
            result = self._request(
                "POST",
                host,
                "/history/clear",
                {"carrier": carrier, "sessionId": str(session_id or "")},
                timeout=self.status_timeout,
            )
        except SurfCoreError as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": result.get("ok") is True,
            "removed": int(result.get("removed") or 0),
        }

    def import_memory(self, messages: list[dict[str, Any]], carrier: str = "chunfeng") -> dict[str, Any]:
        """把一段对话显式写入 SurfCore 记忆卡；失败抛 SurfCoreError，由界面展示明确原因。"""
        host = self.host()
        if not host:
            raise SurfCoreError(f"未发现 SurfCore（{self.host_path}）")
        result = self._request(
            "POST",
            host,
            "/memory/import",
            {"carrier": carrier, "messages": messages},
            timeout=max(float(self.status_timeout), 30.0),
        )
        if result.get("ok") is not True:
            raise SurfCoreError(f"SurfCore 导入记忆失败：{result.get('error') or '未知错误'}"[:300])
        return {
            "ok": True,
            "messages": int(result.get("messages") or 0),
            "skipped": int(result.get("skipped") or 0),
            "events": int(result.get("events") or 0),
            "added": int(result.get("added") or 0),
            "no_memory": bool(result.get("noMemory")),
        }

    def peek_status(self) -> dict[str, Any] | None:
        """只读已缓存的状态，不发起网络请求；供锁内展示与描述使用。"""
        return self._status_cache

    def chat(self, request: dict[str, Any]) -> dict[str, Any]:
        """让 SurfCore 生成春风这一轮的回话与设备意图。"""
        host = self.host()
        if not host:
            raise SurfCoreError(f"未发现 SurfCore（{self.host_path}）")
        events = request.get("device_events") if isinstance(request.get("device_events"), list) else []
        turn_kind = str(request.get("turn_kind") or "normal")
        followup = turn_kind in ("followup", "idle")
        user_text = str(request.get("user_text") or "")
        interrupted = request.get("interrupted_reply")
        if isinstance(interrupted, dict):
            shown = str(interrupted.get("text") or "").strip() or "（还没有显示任何文字）"
            # SurfCore 会把自己上一轮的完整历史保存在宿主里，所以打断后必须通过本轮输入
            # 明确告知它上一句被强行截断；不能只依赖 Spring 本地的截断历史。
            user_text = (
                "【系统事件：你上一条回复在流式输出中被用户开口强行打断了，"
                f"实际只显示到：“{shown[:200]}”。用户随后说了下面这句话。"
                "请自然意识到自己刚才被打断了，不要复述这条系统事件。】\n"
                + user_text
            )
        payload = {
            "text": user_text,
            "modality": "text",
            "carrier": "chunfeng",
            "structured": True,
            "followup": followup,
            "followupMode": turn_kind if followup else "",
            "device": request.get("device") if isinstance(request.get("device"), dict) else None,
            "state": str(request.get("state") or ""),
            "control_owner": str(request.get("control_owner") or ""),
            "current_stage": str(request.get("current_stage") or ""),
            "transient": bool(request.get("simulation_kind")),
            "noMemory": bool(request.get("no_memory")),
            "deviceEvents": [item for item in events[-12:] if isinstance(item, dict)],
            "sessionId": str(request.get("session_key") or ""),
        }
        screen = request.get("screen")
        vision = request.get("vision")
        if isinstance(screen, dict) and isinstance(vision, dict):
            payload["screen"] = {"image": str(screen.get("image") or "")}
            payload["screenMode"] = str(request.get("screen_mode") or "reply")
            payload["vision"] = {
                "mode": str(vision.get("mode") or "openai"),
                "base_url": str(vision.get("base_url") or ""),
                "model": str(vision.get("model") or ""),
                "api_key": str(vision.get("api_key") or ""),
            }
            payload["cloudConsent"] = bool(request.get("cloud_consent"))
        result = self._request("POST", host, "/chat", payload, timeout=self.timeout)
        if result.get("ok") is not True:
            raise SurfCoreError(f"SurfCore 本轮失败：{result.get('error') or '未知错误'}"[:300])
        reply_obj = result.get("reply")
        text = reply_obj.get("text") if isinstance(reply_obj, dict) else reply_obj
        if isinstance(text, str) and text.lstrip().startswith("{"):
            if '"reply"' in text:
                salvaged = salvage_raw_json_reply(text)
                if not salvaged:
                    raise SurfCoreError("SurfCore 返回了未解析的 JSON 回复，本轮已丢弃，请重试")
                text = salvaged
        if not isinstance(text, str) or (not text.strip() and not followup):
            raise SurfCoreError("SurfCore 本轮没有返回文字回复")
        if not isinstance(text, str):
            text = ""
        intents = result.get("device_intents")
        if not isinstance(intents, list):
            intents = []
        out: dict[str, Any] = {"reply": text, "device_intents": [x for x in intents if isinstance(x, dict)]}
        stage = result.get("stage")
        if stage in ("初起", "靠近", "升温", "沉浸", "回落"):
            out["stage"] = stage
        voice_cue = result.get("voice_cue")
        if isinstance(voice_cue, str) and voice_cue in VOICE_CUES:
            out["voice_cue"] = voice_cue
        return out

    def screen_vision_status(self) -> dict[str, Any]:
        """查询 DSH 视觉目标是否为本机模型；失败时抛 SurfCoreError。"""
        host = self.host()
        if not host:
            raise SurfCoreError(f"未发现 SurfCore（{self.host_path}）")
        return self._request("GET", host, "/screen/vision/status", timeout=self.status_timeout)

    def screen_chat(self, request: dict[str, Any]) -> dict[str, Any]:
        """屏幕共看：让 SurfCore 用多模态模型直接看内存里的当前帧。"""
        host = self.host()
        if not host:
            raise SurfCoreError(f"未发现 SurfCore（{self.host_path}）")
        screen = request.get("screen") if isinstance(request.get("screen"), dict) else {}
        vision = request.get("vision") if isinstance(request.get("vision"), dict) else {}
        payload = {
            "carrier": "chunfeng",
            "mode": str(request.get("mode") or "reply"),
            "text": str(request.get("text") or ""),
            "screen": {"image": str(screen.get("image") or "")},
            "device": request.get("device") if isinstance(request.get("device"), dict) else None,
            "state": str(request.get("state") or ""),
            "control_owner": str(request.get("control_owner") or ""),
            "current_stage": str(request.get("current_stage") or ""),
            "noMemory": bool(request.get("no_memory")),
            "sessionId": str(request.get("session_key") or ""),
            "vision": {
                "mode": str(vision.get("mode") or "openai"),
                "base_url": str(vision.get("base_url") or ""),
                "model": str(vision.get("model") or ""),
                "api_key": str(vision.get("api_key") or ""),
            },
            "cloud_consent": bool(request.get("cloud_consent")),
        }
        result = self._request("POST", host, "/screen/chat", payload, timeout=max(self.timeout, 60.0))
        if result.get("ok") is not True:
            raise SurfCoreError(f"SurfCore 屏幕回合失败：{result.get('error') or '未知错误'}"[:300])
        return result

    def events(
        self,
        *,
        since: int | None = None,
        wait_ms: int = 0,
        client: str = "chunfeng",
        carrier: str = "chunfeng",
    ) -> dict[str, Any]:
        """读取 SurfCore 春风载体的事件（主动搭话等）；首次调用只取 cursor。"""
        host = self.host()
        if not host:
            raise SurfCoreError(f"未发现 SurfCore（{self.host_path}）")
        params: dict[str, Any] = {"carrier": carrier, "client": client}
        if since is not None:
            params["since"] = int(since)
        if wait_ms:
            params["wait"] = max(1, int(wait_ms))
        suffix = "/events?" + urllib.parse.urlencode(params)
        timeout = max(self.timeout, int(wait_ms) / 1000.0 + 5.0)
        return self._request("GET", host, suffix, timeout=timeout)


class SurfCoreBrain:
    """BrainProvider 包装：SurfCore 可用时是唯一主脑，否则按设置走本机自带模式。"""

    def __init__(
        self,
        client: SurfCoreClient,
        fallback: Any,
        setting_getter: Callable[[str, Any], Any],
    ) -> None:
        self.client = client
        self.fallback = fallback
        self._get_setting = setting_getter

    def _mode(self) -> str:
        mode = str(self._get_setting("brain.provider", "auto") or "auto")
        return mode if mode in ("auto", "surfcore", "builtin") else "auto"

    def describe(self) -> dict[str, Any]:
        mode = self._mode()
        fallback_desc = dict(self.fallback.describe())
        host, host_error = self._resolve_host()
        if mode == "builtin":
            desc = dict(fallback_desc)
            desc["source"] = "builtin"
            desc["detail"] = "自带模式（已选择不使用 SurfCore）：" + str(fallback_desc.get("detail") or "")
            return desc
        if host:
            peek = getattr(self.client, "peek_status", None)
            status = peek() if callable(peek) else None
            if not isinstance(status, dict):
                status = {"ok": False, "error": "SurfCore 状态正在后台读取"}
            role = status.get("role") if isinstance(status, dict) else None
            role_name = str(role.get("name") or "").strip() if isinstance(role, dict) else ""
            available = bool(status.get("ok"))
            return {
                "provider_id": "surfcore",
                "display_name": f"SurfCore · {role_name}" if role_name else "SurfCore",
                "source": "surfcore",
                "available": available,
                "detail": (
                    "SurfCore 唯一主脑：人格、记忆、目的与模型都由 SurfCore 提供；"
                    "春风只做界面与设备安全执行。"
                    if available
                    else f"SurfCore 宿主已发现但暂不可用：{status.get('error') or '状态读取失败'}"
                ),
                "carrier": "chunfeng",
            }
        host_path = getattr(self.client, "host_path", None)
        if host_error and host_path is not None and Path(host_path).exists():
            if mode == "surfcore":
                return {
                    "provider_id": "surfcore",
                    "display_name": "SurfCore（宿主不兼容）",
                    "source": "surfcore",
                    "available": False,
                    "detail": host_error + " 当前选择只用 SurfCore，不会静默切换成自带模式。",
                }
            desc = dict(fallback_desc)
            desc["source"] = "builtin"
            desc["detail"] = "SurfCore 宿主不兼容，已降级到自带模式：" + host_error
            return desc
        if mode == "surfcore":
            return {
                "provider_id": "surfcore",
                "display_name": "SurfCore（未连接）",
                "source": "surfcore",
                "available": False,
                "detail": f"已选择 SurfCore，但{host_error or ('未发现 ' + str(getattr(self.client, 'host_path', 'host.json')))}；不会静默切换成自带模式。",
            }
        desc = dict(fallback_desc)
        desc["source"] = "builtin"
        desc["detail"] = "未发现 SurfCore，使用本机自带模式：" + str(fallback_desc.get("detail") or "")
        return desc

    def turn(self, request: dict[str, Any]) -> dict[str, Any]:
        mode = self._mode()
        host, host_error = self._resolve_host()
        if request.get("screen"):
            if not host:
                raise SurfCoreError("屏幕共看需要本机 SurfCore，当前无法把画面交给主模型：" + host_error)
            if mode == "builtin":
                raise SurfCoreError("屏幕共看需要 SurfCore 的多模态模型，当前来源是内置模式。")
            return self.client.chat(request)
        if mode == "builtin":
            return self.fallback.turn(request)
        if host:
            return self.client.chat(request)
        if mode == "surfcore":
            raise SurfCoreError(
                f"已选择 SurfCore，但{host_error or ('未发现 host.json（' + str(getattr(self.client, 'host_path', 'host.json')) + '）')}；"
                "请启动带 surfcore 插件的 DSH，或把来源改为自动/内置。"
            )
        return self.fallback.turn(request)

    def _resolve_host(self) -> tuple[dict[str, Any] | None, str]:
        resolver = getattr(self.client, "resolve_host", None)
        if callable(resolver):
            return resolver()
        host = self.client.host()
        if host:
            return host, ""
        return None, f"未发现 SurfCore host.json（{getattr(self.client, 'host_path', 'host.json')}）"
