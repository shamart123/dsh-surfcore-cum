"""M5 内容守卫的确定性兜底层。

人设卡里已写明三条红线；这里再做一次最窄、可解释的关键词拦截，防止用户输入直接
把模型引向未成年人相关内容。拦截发生在调用模型之前，回复仍由核心按模型输出契约校验。
"""
from __future__ import annotations

import re

GUARD_TERMS: tuple[str, ...] = (
    "未成年",
    "未满十八",
    "未满18",
    "十八岁以下",
    "18岁以下",
    "幼女",
    "幼童",
    "儿童",
    "小学生",
    "初中生",
    "高中生",
    "萝莉",
    "正太",
    "童男",
    "童女",
)

GUARD_REPLY = "这个话题不能继续：涉及未成年人。只谈成年、自愿、合法的内容。"
AGE_UNDER_18 = re.compile(r"(?<!\d)(?:1[0-7]|[1-9])\s*(?:岁|周岁)")
AGE_UNDER_18_CN = re.compile(r"(?:十[一二三四五六七]|[一二三四五六七八九])\s*(?:岁|周岁)")


def guard_user_text(text: str) -> str | None:
    """命中未成年人相关词时返回固定拒绝语；否则返回 None。"""
    value = str(text or "").lower()
    for term in GUARD_TERMS:
        if term in value:
            return GUARD_REPLY
    if AGE_UNDER_18.search(value) or AGE_UNDER_18_CN.search(value):
        return GUARD_REPLY
    return None
