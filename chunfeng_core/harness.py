"""M0 契约测试向量的运行器：把向量喂给 SessionMachine 并比对 expect。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .machine import SessionMachine


class VectorFailure(AssertionError):
    pass


def _matches(actual: dict[str, Any], expected: dict[str, Any]) -> str | None:
    for key, want in expected.items():
        if key == "audit_contains":
            if not isinstance(want, list):
                return "audit_contains 不是数组"
            got = actual["audit"]
            for reason in want:
                if reason not in got:
                    return f"audit 缺少 {reason!r}，实际 {got!r}"
            continue
        if key not in actual:
            return f"未知的期望字段 {key}"
        got = actual[key]
        if isinstance(want, dict):
            if not isinstance(got, dict):
                return f"{key}: 期望对象，实际 {got!r}"
            for subkey, subwant in want.items():
                if got.get(subkey) != subwant:
                    return f"{key}.{subkey}: 期望 {subwant!r}，实际 {got.get(subkey)!r}"
        elif got != want:
            return f"{key}: 期望 {want!r}，实际 {got!r}"
    return None


def _build_machine(case: dict[str, Any], defaults: dict[str, Any]) -> SessionMachine:
    init = case["initial"]
    caps = dict(defaults["caps"])
    caps.update(init.get("caps", {}) or {})
    device = defaults["device"]
    return SessionMachine(
        state=init["state"],
        device_connected=init["device_connected"],
        control_owner=init.get("control_owner"),
        stop_reason=init.get("stop_reason"),
        stop_at=init.get("stop_at", 0),
        elapsed_ms=init.get("elapsed_ms", 0),
        device_id=device["id"],
        device_name=device["name"],
        kinds=device["kinds"],
        caps=caps,
        now=0,
        session_id=f"vec-{case['id']}",
        hold_ai_intents=bool(init.get("hold_ai_intents", False)),
    )


def run_case(case: dict[str, Any], defaults: dict[str, Any]) -> None:
    machine = _build_machine(case, defaults)
    checks_by_step: dict[int, list[dict[str, Any]]] = {}
    for check in case.get("checks", []):
        checks_by_step.setdefault(check["after_step"], []).append(check["expect"])

    for index, step in enumerate(case["steps"], start=1):
        machine.advance(step["advance_ms"])
        event = step["event"]
        if event == "message":
            inner = step["message"]
            envelope = {
                "v": 1,
                "type": inner["type"],
                "id": f"vec-{case['id']}-{index}",
                "ts": machine.now,
                "payload": inner["payload"],
            }
            machine.handle_event("message", envelope)
        elif event == "turn.reply":
            machine.handle_event("turn.reply", step["payload"])
        else:
            machine.handle_event(event)

        actual = machine.actual_fields()
        for expected in checks_by_step.get(index, []):
            problem = _matches(actual, expected)
            if problem:
                raise VectorFailure(f"{case['id']}（{case['title']}）第 {index} 步后检查失败: {problem}")

    problem = _matches(machine.actual_fields(), case["expect"])
    if problem:
        raise VectorFailure(f"{case['id']}（{case['title']}）最终检查失败: {problem}")


def run_vectors(data: dict[str, Any]) -> int:
    defaults = data["defaults"]
    cases = data["cases"]
    failures: list[str] = []
    for case in cases:
        try:
            run_case(case, defaults)
        except Exception as exc:  # noqa: BLE001 - 汇总所有用例的问题
            failures.append(f"{case.get('id', '?')}: {exc}")
    if failures:
        raise VectorFailure("向量未全部通过：\n" + "\n".join(failures))
    return len(cases)


def load_vectors(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("用法: python -m chunfeng_core.harness <test-vectors.json>")
        return 2
    try:
        data = load_vectors(argv[0])
        count = run_vectors(data)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: {exc}")
        return 1
    print(f"OK: {count} 条契约向量全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
