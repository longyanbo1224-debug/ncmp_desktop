"""只读诊断输出（P5）。

设计约束（与上游 ``src/core/diagnostics.py`` 一致）：
- **只读**：只发查询请求，不提交任何评分；
- **不落盘**：原始响应与会话数据一律不写文件、不进日志；
- **白名单**：只挑固定的几组数值字段，任何任意响应字段都不进报告；
- **脱敏**：只有显式传入 ``salt`` 时才输出逐条明细，且作品 id 一律
  ``sha256(salt + id)[:32]``，报告里永远不会出现 Cookie / 手机号 / token 明文。

报告的用途是「复制出来贴给维护者看」，所以字段宁少勿多。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import string
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

# ---------------------------------------------------------------------------
# 固定只读端点（操作与 URL 都写死，不接受外部输入）
# ---------------------------------------------------------------------------
_HOST = "https://interface.music.163.com"
_QUERIES = {
    "user": "/weapi/music/partner/user/info/get",
    "home": "/weapi/music/partner/home/get",
    "latest": "/weapi/music/partner/latest/settle/period/get",
    "period": "/weapi/music/partner/period/result/get",
    "week": "/weapi/music/partner/week/result/get",
    "rights": "/weapi/music/partner/song/pick/right/get",
    "daily": "/api/music/partner/daily/task/get",
    "extra": "/api/music/partner/extra/wait/evaluate/work/list",
}
#: 结算周期标识，形如 ``MMD-1700000000000-3-2``
SECTION = re.compile(r"(MMD-[0-9]{13})-([1-9][0-9]{0,3})-([1-4])")
#: 这些响应码代表登录/风控层面出问题，继续查下去只会刷更多失败请求
_AUTH_FAILURES = {301, 302, 401, 403, 429, 703, 8821, -460}

_MODULUS = int(
    "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17"
    "a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda92557c9387011"
    "4af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d813cfe4875d3e82047b97ddef5"
    "2741d546b8e289dc6935b3ece0462db0a22b8e7", 16)


class StopReading(Exception):
    """本次运行不再允许发更多请求。"""


def _object(value: Any) -> Dict:
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------------------
# weapi 参数编码（纯本地计算，无网络）
# ---------------------------------------------------------------------------
def _encode(data: dict) -> dict:
    key = "".join(secrets.choice(string.ascii_letters + string.digits)
                  for _ in range(16)).encode()

    def encrypt(value: bytes, password: bytes) -> bytes:
        cipher = AES.new(password, AES.MODE_CBC, b"0102030405060708")
        return base64.b64encode(cipher.encrypt(pad(value, AES.block_size)))

    first = encrypt(json.dumps(data).encode(), b"0CoJUm6Qyw8W8jud")
    encrypted_key = pow(int.from_bytes(key[::-1], "big"), 65537, _MODULUS)
    return {"params": encrypt(first, key).decode(),
            "encSecKey": format(encrypted_key, "0256x")}


# ---------------------------------------------------------------------------
# 读取器
# ---------------------------------------------------------------------------
class PartnerReader:
    """固定端点的只读读取器。

    ``codes`` 记录每个查询的响应码（或 ``http_xxx`` / ``network_error`` /
    ``invalid_response`` / ``no_data``），这部分会进诊断报告——它是判断
    「到底卡在哪一步」最有用的信息，而且不含任何敏感内容。
    """

    def __init__(self, session):
        self.session = session
        self.codes: Dict[str, Any] = {}

    def read(self, query: str, section: Optional[str] = None):
        path = _QUERIES[query]
        label = query
        if query == "week":
            match = SECTION.fullmatch(section or "")
            if not match:
                raise ValueError("invalid week")
            label = f"week_{match[2]}_{match[3]}"
        elif section is not None:
            raise ValueError("unexpected week")
        options = dict(headers={"Referer": "https://mp.music.163.com/"},
                       allow_redirects=False, timeout=(5, 15))
        try:
            if path.startswith("/api/"):
                response = self.session.get(_HOST + path, **options)
            else:
                csrf = self.session.cookies["__csrf"]
                params = {"csrf_token": csrf}
                if section:
                    params["period"] = section
                body = _encode(params)
                response = self.session.post(_HOST + path,
                                             params={"csrf_token": csrf},
                                             data=body, **options)
            if response.status_code != 200:
                try:
                    error = response.json()
                except ValueError:
                    error = None
                if isinstance(error, dict) and str(error.get("code")) == "8821":
                    self.codes[label] = 8821
                    raise StopReading
                self.codes[label] = f"http_{response.status_code}"
                if 300 <= response.status_code < 400 or response.status_code in _AUTH_FAILURES:
                    raise StopReading
                return None
            reply = response.json()
            if not isinstance(reply, dict) or not re.fullmatch(r"-?[0-9]{1,5}", str(reply.get("code"))):
                raise ValueError
            code = self.codes[label] = int(reply["code"])
            if code in _AUTH_FAILURES:
                raise StopReading
            if code == 200 and isinstance(reply.get("data"), (dict, list)):
                return reply["data"]
            if code == 200:
                self.codes[label] = "no_data"
        except requests.RequestException:
            self.codes[label] = "network_error"
            raise StopReading from None
        except ValueError:
            self.codes[label] = "invalid_response"
        return None


def matches_week(data, section: str) -> bool:
    """返回的周数据必须真的是所请求的那一周。

    接口在查不到历史周时会把最新一周的数据回给你——不校验就会把
    「最新一周」当成「历史某周」写进报告，那比没有数据更糟。
    """
    match = SECTION.fullmatch(section)
    return (match is not None and isinstance(data, dict)
            and type(data.get("period")) is int and type(data.get("week")) is int
            and data["period"] == int(match[2]) and data["week"] == int(match[3])
            and data.get("sectionPeriod", section) == section)


# ---------------------------------------------------------------------------
# 字段白名单
# ---------------------------------------------------------------------------
def _numbers(data: Any, keys: str) -> Dict[str, Any]:
    """只挑取值有界的数值字段，任何任意响应字段都不进报告。"""
    result: Dict[str, Any] = {}
    if not isinstance(data, dict):
        return result
    for key in keys.split():
        value = data.get(key)
        if type(value) in (int, float) and -10000 <= value <= 10000000:
            result[key] = value
    return result


_LIST_KEY_RE = re.compile(r"[a-z][A-Za-z]{0,30}(?:Works|List|Records|Songs)")
_ROW_KEYS = ("top3", "accurateWorks", "excellentWorks", "works", "records", "evaluateWorks")


def _summary(data: Any, salt: Optional[str]) -> Dict[str, Any]:
    """一期结算结果的摘要。

    有 ``salt`` 才附逐条明细，且 id 一律 sha256 脱敏；没有 salt 时只给
    「有多少条 / 其中多少条带均分 / 多少条带分布」这类计数。
    """
    data = _object(data)
    summary = _numbers(data, "period week integral")
    evaluation = _object(data.get("evaluation"))
    summary["evaluation"] = _numbers(
        evaluation, "evaluateCount basicIntegral accuracyIntegral accurateCount accurateRate")
    summary["otherLists"] = {
        key: len(items) for key, items in data.items()
        if isinstance(items, list) and _LIST_KEY_RE.fullmatch(key)
        and key not in ("accurateWorks", "excellentWorks", "evaluateWorks")
    }
    for key in _ROW_KEYS:
        rows = data.get(key)
        if not isinstance(rows, list):
            continue
        scores: List[Dict[str, Any]] = []
        for raw in rows:
            row = _object(raw)
            work = _object(row.get("work"))
            score = _numbers(row, "score avgScore accuracy accuracyIntegral "
                                  "basicIntegral evaluateCount")
            if isinstance(row.get("scoreStats"), dict):
                score["scoreStats"] = _numbers(row["scoreStats"], "1 2 3 4 5")
            if isinstance(row.get("scorePercentMap"), dict):
                score["percentages"] = _numbers(row["scorePercentMap"], "1 2 3 4 5")
            if salt:
                work_id = str(work.get("id") or row.get("workId") or "")
                if re.fullmatch("[0-9]{1,20}", work_id):
                    pepper = salt.encode() if isinstance(salt, str) else bytes(salt)
                    score["ref"] = hashlib.sha256(
                        pepper + work_id.encode()).hexdigest()[:32]
            scores.append(score)
        summary[key] = {
            "count": len(scores),
            "withAverage": sum("avgScore" in score for score in scores),
            "withDistribution": sum(bool(score.get("scoreStats")) for score in scores),
        }
        if salt:
            summary[key]["items"] = scores
    return summary


def _tasks(rows: Iterable) -> Dict[str, Any]:
    """任务行的结构统计（维度组合 / 哪些字段非空），不含任何作品内容。"""
    rows = list(rows or [])
    dimensions: Counter = Counter()
    fields: Counter = Counter()
    for item in rows:
        row = _object(item)
        work = _object(row.get("work"))
        dims = work.get("supportExtraEvaTypes") or row.get("supportExtraEvaTypes")
        if isinstance(dims, list) and all(type(i) is int and 0 <= i <= 10 for i in dims):
            dimensions[",".join(map(str, sorted(set(dims)))) or "empty"] += 1
        else:
            dimensions["unknown"] += 1
        for key in ("extraScore", "score", "userScore", "avgScore",
                    "goodRate", "style", "lyricContent"):
            if row.get(key) or work.get(key):
                fields[key] += 1
        if row.get("completed") is True:
            fields["completed"] += 1
    return {"rows": len(rows), "completed": fields.pop("completed", 0),
            "dimensions": dict(dimensions), "nonempty": dict(fields)}


def _weeks(reader: PartnerReader, latest: Dict, periods, salt, results: Dict) -> None:
    match = SECTION.fullmatch(str(latest.get("sectionPeriod", "")))
    if not match:
        results["error"] = "no_settled_week"
        return
    prefix, last, week = match[1], int(match[2]), int(match[3])
    targets = [(last, week)]
    for period in periods:
        if 1 <= period <= last:
            targets.extend((period, w) for w in range(week if period == last else 4, 0, -1))
    for p, w in dict.fromkeys(targets):
        section = f"{prefix}-{p}-{w}"
        data = _object(reader.read("week", section))
        if not data:
            results[f"{p}-{w}"] = {"error": "week_unavailable"}
            break
        # 绝不把「回退到最新一周」当成历史结果写进报告
        if not matches_week(data, section):
            results[f"{p}-{w}"] = {"error": "unexpected_week", **_numbers(data, "period week")}
            break
        results[f"{p}-{w}"] = _summary(data, salt)


# ---------------------------------------------------------------------------
# Cookie 装载
# ---------------------------------------------------------------------------
def _config_get(config: Any, key: str) -> str:
    if config is None:
        return ""
    if isinstance(config, dict):
        return str(config.get(key) or "")
    getter = getattr(config, "get", None)
    if callable(getter):
        try:
            return str(getter(key) or "")
        except Exception:
            return ""
    return ""


def _apply_cookies(session, config: Any) -> bool:
    """把配置里的 Cookie 装进会话；缺任一个就返回 False。"""
    music_u = _config_get(config, "Cookie_MUSIC_U")
    csrf = _config_get(config, "Cookie___csrf")
    if not music_u or not csrf:
        return False
    for name, value in (("MUSIC_U", music_u), ("__csrf", csrf)):
        session.cookies.set(name, value, domain=".music.163.com", secure=True)
    return True


def _session_check(session, logger) -> str:
    """用现有的 CookieValidator 验一次登录态。

    返回 ``"ok"`` / ``"expired"`` / ``"verification_required"`` /
    ``"no_partner_permission"`` / ``"session_check_exception"`` /
    ``"session_check_unknown"``。

    校验器把异常都吃成 ``(False, 文案)``，所以这里靠文案区分：
    8821 是「需要行为验证码」，「失效 / 未正确设置」是真的没登录，
    「合伙人权限」是账号没有音乐合伙人资格——这三类处置方式完全不同，
    不能都塞进同一个兜底桶里。校验器自己抛异常则是网络/解析层面的问题，
    与 Cookie 本身无关，单独记一类。
    """
    from core.validators.cookie import CookieValidator

    try:
        ok, message = CookieValidator(session, logger).validate()
    except Exception:
        return "session_check_exception"
    if ok:
        return "ok"
    text = str(message)
    if "8821" in text or "验证码" in text:
        return "verification_required"
    if "失效" in text or "未正确设置" in text:
        return "expired"
    if "合伙人权限" in text or "任务访问权限" in text:
        return "no_partner_permission"
    return "session_check_unknown"


def collect(session, config, logger, periods=(), *, salt: Optional[str] = None) -> Dict[str, Any]:
    """汇总最近一期结算与最多两个指定周期的只读诊断信息。

    不写任何文件、不打印任何凭据。``periods`` 最多两个，元素必须是
    1..9999 的 int（bool 不算）。
    """
    periods = tuple(periods or ())
    if len(periods) > 2 or any(type(p) is not int or not 1 <= p <= 9999 for p in periods):
        raise ValueError("invalid periods")
    reader = PartnerReader(session)
    report: Dict[str, Any] = {"queries": reader.codes}
    if not _apply_cookies(session, config):
        return {"error": "missing_cookie"}

    state = _session_check(session, logger)
    if state == "expired":
        return {"error": "expired_cookie"}
    if state != "ok":
        report["error"] = state
        return report

    try:
        user = _object(reader.read("user"))
        report["user"] = _numbers(user, "integral evaluateCount pickCount recCount")
        if user.get("status") in ("NORMAL", "ELIMINATED"):
            report["user"]["status"] = user["status"]
        if user.get("status") == "ELIMINATED":
            raise StopReading
        home = _object(reader.read("home"))
        report["home"] = {**_numbers(home, "period week"),
                          **_numbers(_object(home.get("integral")),
                                     "integral currentWeekIntegral")}
        latest = _object(reader.read("latest"))
        period = _object(reader.read("period"))
        if period:
            report["period"] = _summary(period, salt)
        report["weeks"] = {}
        _weeks(reader, latest, periods, salt, report["weeks"])
        daily = _object(reader.read("daily"))
        if daily:
            report["daily"] = _numbers(daily, "count completedCount integral dailyTaskScoreLimit")
            limits = _object(daily.get("dailyTaskScoreLimit"))
            if limits:
                keys = [key for key in limits
                        if re.fullmatch(r"[a-zA-Z]{1,44}", key)
                        and re.search("score|limit|count|integral", key, re.I)]
                report["daily"]["limits"] = _numbers(limits, " ".join(keys))
            if isinstance(daily.get("works"), list):
                report["daily"].update(_tasks(daily["works"]))
        extra = reader.read("extra")
        if isinstance(extra, list):
            report["extra"] = _tasks(extra)
        rights = reader.read("rights")
        if isinstance(rights, list):
            report["rights"] = {"count": len(rights),
                                "withAverage": sum("avgScore" in _object(r) for r in rights)}
    except StopReading:
        report["error"] = "stopped"
    except requests.RequestException:
        # 读取中途断网：和「登录态检查」完全是两回事，别混进同一个桶
        report["error"] = "network_error"
    except Exception:
        report["error"] = "read_failed"
    return report
