"""任务失败原因分类。

原来失败一律显示「任务执行失败」，但对非技术用户来说，
网络超时 / 风控拦截 / Cookie 失效是三件完全不同的事，
处理方式也完全不同（等一会重试 / 调大等待时间 / 重新登录）。
这里按异常类型和错误文案分五类，并给出对应的下一步建议。

分类顺序很关键：**网络类优先判**。因为 ``验证用户信息失败: <内层异常>``
这种包装过的消息里既有"验证用户信息"（像 Cookie 问题）又有网络错误的原文，
先判网络才不会误报成 Cookie 失效。
"""
from __future__ import annotations

import re
from typing import List, Tuple

COOKIE = "cookie"
RISK = "risk"
NETWORK = "network"
API = "api"
UNKNOWN = "unknown"
#: 评分请求的写入结果无法确认（超时 / 断连 / 响应不是 JSON，且回查服务端也确认不到）
UNCERTAIN = "uncertain"

#: 分类 → 给人看的标签
LABELS = {
    COOKIE: "Cookie 失效",
    RISK: "风控拦截",
    NETWORK: "网络异常",
    API: "接口返回错误",
    UNKNOWN: "未知错误",
    UNCERTAIN: "提交结果待确认",
}

#: 分类 → 下一步建议（界面上显示，也进失败邮件）
HINTS = {
    COOKIE: "到「账号」页重新扫码登录，Cookie 恢复后定时任务会自动继续。",
    RISK: "网易限制了请求频率。别马上重试——把「等待时间」调大一点，"
          "或者换一个执行时间。",
    NETWORK: "网络不通或超时。检查网络后重试；如果开着代理或 VPN，"
             "关掉再试一次。",
    API: "网易接口返回了非预期结果。稍后重试；如果反复出现，"
         "把「设置 → 运行日志」里的日志附上反馈。",
    UNKNOWN: "打开「任务」页看日志，里面有具体的报错原文。",
    UNCERTAIN: "这一首可能已经评上了，先别重跑。到「今日」页核对一下"
               "这首歌到底评没评上，确认后再继续。",
}

#: 网络类失败可以自动重试一次；其余一律不重试
RETRYABLE = frozenset({NETWORK})


class TaskError(RuntimeError):
    """任务层面、可以安全展示给用户的错误。

    文案只描述「发生了什么 / 该怎么办」，不含 Cookie、接口原文等敏感内容。
    """


class UncertainSubmission(TaskError):
    """一次评分请求的写入结果无法确认。

    超时 / 断连 / 响应不是 JSON 之后回查服务端也确认不到——**既不能当成功，
    也不能当失败**：当成成功可能漏评，当成失败继续跑就会重复评分。
    抛出它意味着上层必须**中止本轮**，绝不能接着评下一首。
    """

_NETWORK_KEYWORDS = (
    "timeout", "timed out", "connection", "max retries", "unreachable",
    "name resolution", "proxy", "ssl", "network", "网络", "超时", "连接",
)
_RISK_KEYWORDS = (
    "风控", "频繁", "操作过于", "限制", "异常流量", "安全验证", "验证码",
    "cheat", "risk",
)
_COOKIE_KEYWORDS = (
    "需要登录", "未登录", "登录已过期", "登录失效", "登录状态",
    "cookie", "获取用户信息失败", "认证", "鉴权",
)

#: 从 ``(响应码: -460)`` 这种文案里抠出数字
_CODE_RE = re.compile(r"响应码[:：]\s*(-?\d+)")

_RISK_CODES = {"-460", "-461", "-462", "8821"}
_COOKIE_CODES = {"301", "-2", "-10", "250"}


def _chain(exc) -> List[BaseException]:
    """把异常链摊平（``raise ... from ...`` 会串成 __cause__）。"""
    out: List[BaseException] = []
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        out.append(cur)
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
    return out


def _is_network_exception(exc) -> bool:
    """异常链里有没有 requests 的网络类异常。"""
    try:
        import requests
    except Exception:
        return False
    types = (
        requests.exceptions.Timeout,
        requests.exceptions.ConnectionError,
        requests.exceptions.SSLError,
        requests.exceptions.ProxyError,
        requests.exceptions.ChunkedEncodingError,
    )
    return any(isinstance(e, types) for e in _chain(exc))


def _text(exc) -> str:
    return " ".join(str(e) for e in _chain(exc)).lower()


def _codes(text: str) -> List[str]:
    return _CODE_RE.findall(text)


def classify(exc) -> Tuple[str, str, str]:
    """把异常归到五类之一。

    :returns: ``(分类, 标签, 下一步建议)``。``exc`` 为 None 时返回「未知」。
    """
    if exc is None:
        return UNKNOWN, LABELS[UNKNOWN], HINTS[UNKNOWN]

    # 0. 提交结果不明必须最先判：它的异常链里通常带着 requests 的超时 / 断连，
    #    落到下面的网络分支会被当成「重试一次就好」——而重跑正是这里要防的事。
    if isinstance(exc, UncertainSubmission):
        return UNCERTAIN, LABELS[UNCERTAIN], HINTS[UNCERTAIN]

    text = _text(exc)
    codes = set(_codes(str(exc)))

    # 1. 网络类优先：包装过的消息里同时含"验证用户信息"和网络错误原文，
    #    先判网络才不会误报成 Cookie 失效
    if _is_network_exception(exc) or any(k in text for k in _NETWORK_KEYWORDS):
        return NETWORK, LABELS[NETWORK], HINTS[NETWORK]

    # 2. 风控
    if codes & _RISK_CODES or any(k in text for k in _RISK_KEYWORDS):
        return RISK, LABELS[RISK], HINTS[RISK]

    # 3. Cookie
    if codes & _COOKIE_CODES or any(k in text for k in _COOKIE_KEYWORDS):
        return COOKIE, LABELS[COOKIE], HINTS[COOKIE]

    # 4. 接口明确返回了错误码
    if codes:
        return API, LABELS[API], HINTS[API]

    return UNKNOWN, LABELS[UNKNOWN], HINTS[UNKNOWN]
