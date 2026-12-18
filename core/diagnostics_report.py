"""把 ``core.diagnostics.collect()`` 的结果渲染成可复制的纯文本报告。

供设置页「复制诊断信息」按钮使用。报告里只会出现
:func:`core.diagnostics.collect` 已经白名单化的内容——渲染层不再新增任何字段，
并且额外做一层凭据兜底脱敏，防止将来上游字段变动把 Cookie 带出来。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

#: 兜底脱敏：万一上游把凭据带进了结构里，渲染时也一律打掉
_SECRET_PATTERNS = (
    (re.compile(r"(MUSIC_U\s*[=:]\s*)[^\s;,]+", re.I), r"\1***"),
    (re.compile(r"(__csrf\s*[=:]\s*)[^\s;,]+", re.I), r"\1***"),
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)\S+"), r"\1***"),
    (re.compile(r"(?i)((?:api_?key|token|password|secret)\"?\s*[:=]\s*\"?)[^\s\",}]{4,}"),
     r"\1***"),
    (re.compile(r"\b1[3-9][0-9]{9}\b"), "***手机号***"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "***邮箱***"),
)

#: 顶层节 → 标题
_SECTION_TITLES = (
    ("queries", "接口响应码"),
    ("user", "账号"),
    ("home", "首页"),
    ("period", "本期结算"),
    ("weeks", "历史周"),
    ("daily", "每日任务"),
    ("extra", "额外任务"),
    ("rights", "领奖资格"),
)

_ERROR_TEXT = {
    "missing_cookie": "未配置 Cookie（Cookie_MUSIC_U / Cookie___csrf 缺失）",
    "expired_cookie": "Cookie 已失效，需要重新登录",
    "verification_required": "网易云要求行为验证码（8821），本次已停止",
    "no_partner_permission": "账号没有音乐合伙人权限，任务接口拒绝访问",
    "session_check_exception": "登录态校验器自己抛了异常（网络或响应解析问题，与 Cookie 无关）",
    "session_check_unknown": "登录态校验未通过，但原因文案不在已知分类里",
    "network_error": "读取中途网络中断，后面的查询没有继续",
    "read_failed": "读取过程中出现未预期的错误，后面的查询没有继续",
    "stopped": "读取过程中被服务端中断（登录失效或风控），后面的查询没有继续",
    "no_settled_week": "没有已结算的周期，无法定位周数据",
}


def _scrub(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if not value:
            return "（空）"
        return ", ".join(f"{k}={_format_value(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        if not value:
            return "（空）"
        return f"[{len(value)} 项] " + ", ".join(_format_value(v) for v in value)
    return str(value)


def _lines_of(section: Any, prefix: str = "") -> List[str]:
    """把一节渲染成 ``键: 值`` 行；嵌套一层缩进。"""
    out: List[str] = []
    if isinstance(section, dict):
        if not section:
            out.append(f"{prefix}（无数据）")
            return out
        for key, value in section.items():
            if isinstance(value, dict) and value:
                out.append(f"{prefix}{key}:")
                out.extend(_lines_of(value, prefix + "  "))
            else:
                out.append(f"{prefix}{key}: {_format_value(value)}")
        return out
    out.append(f"{prefix}{_format_value(section)}")
    return out


def account_of(diag: Dict[str, Any]) -> str:
    """账号标识：诊断结果里只有数值，账号一律显示为「已脱敏」。"""
    if not isinstance(diag, dict):
        return "已脱敏"
    user = diag.get("user")
    if isinstance(user, dict) and user:
        return "已脱敏（账号数值已采集）"
    return "已脱敏"


def render(diag: Optional[Dict[str, Any]]) -> str:
    """把 ``collect()`` 的结果渲染成纯文本报告。

    :param diag: :func:`core.diagnostics.collect` 的返回值，也可以是
        ``{"error": "..."}`` 这种提前返回的结构。
    :returns: 可直接复制进剪贴板的多行纯文本。
    """
    diag = diag if isinstance(diag, dict) else {"error": "invalid_report"}
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: List[str] = [
        "ncmp desktop 诊断信息（只读）",
        f"生成时间: {stamp}",
        f"账号: {account_of(diag)}",
        "说明: 本报告不含 Cookie、手机号、密码、token 等任何凭据明文。",
        "",
    ]

    error = diag.get("error")
    if error:
        lines.append(f"错误: {error} — {_ERROR_TEXT.get(str(error), '未知错误')}")
        lines.append("")

    for key, title in _SECTION_TITLES:
        if key not in diag:
            continue
        lines.append(f"== {title} ==")
        lines.extend(_lines_of(diag[key]))
        lines.append("")

    unknown = [k for k in diag
               if k not in {name for name, _ in _SECTION_TITLES} and k != "error"]
    if unknown:
        lines.append("== 其他 ==")
        for key in unknown:
            lines.append(f"{key}: {_format_value(diag[key])}")
        lines.append("")

    return _scrub("\n".join(lines).rstrip() + "\n")
