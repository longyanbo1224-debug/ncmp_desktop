"""五档对照实验的桌面端进度存储。

只管实验这一块：当日槽位、待确认的 pending、周结算后的实验汇总。
普通评分账本仍由 ``core.rating_ledger`` 负责，两者互不干扰。

落盘顺序是硬要求：**先写 pending，再发请求**。请求超时后哪怕结果不明，
磁盘上也留着「这一首已经提交过」的证据，重跑不会重复评分。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.experiment import (TRIAL_TAG, combine_trials, is_trial, next_arm,
                             valid_slots, valid_trial)
from core.utils.errors import TaskError, UncertainSubmission
from core.validators.rows import valid_id

#: 进度文件默认位置
DEFAULT_PATH = Path(os.path.expanduser("~")) / ".ncmp_desktop" / "trial_progress.json"

_HEX32 = re.compile(r"[0-9a-f]{32}")
_WEEK = re.compile(r"[1-9]\d{0,3}-[1-4]")
_CORRUPT = "进度文件已损坏，为防止重复评分，本次停止。"


def today() -> date:
    """任务日按北京时间算。"""
    return datetime.now(timezone(timedelta(hours=8))).date()


def fingerprint(salt: bytes, value: Any) -> str:
    return hashlib.sha256(salt + str(value).encode()).hexdigest()[:32]


def default_path() -> Path:
    override = os.getenv("NCMP_TRIAL_STATE_DIR")
    if override:
        return Path(override) / "trial_progress.json"
    return DEFAULT_PATH


def _ref(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX32.fullmatch(value))


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _entry(pair: Any) -> bool:
    """``[ref, score, extra]`` 或实验条目 ``[ref, score, extra, TRIAL_TAG]``。"""
    if not (isinstance(pair, list) and len(pair) in (3, 4)
            and _ref(pair[0]) and type(pair[1]) is int and 1 <= pair[1] <= 5
            and type(pair[2]) is bool):
        return False
    return len(pair) == 3 or pair[3] == TRIAL_TAG


def _valid_day(day: Any) -> bool:
    if not isinstance(day, dict):
        return False
    fields = {"ratings", "extra"}
    optional = {"pending", "observed", "week"}
    if not fields <= day.keys() <= fields | optional:
        return False
    if "week" in day and not (isinstance(day["week"], str) and _WEEK.fullmatch(day["week"])):
        return False
    ratings, pending = day["ratings"], day.get("pending")
    if not (_count(day["extra"]) and isinstance(ratings, dict)
            and all(_ref(k) and _entry(v) for k, v in ratings.items())):
        return False
    observed = day.get("observed", [])
    if not (isinstance(observed, list) and all(_ref(k) for k in observed)):
        return False
    if pending is not None:
        if not (_entry(pending) and pending[0] not in ratings):
            return False
    entries = [v[1:] for v in ratings.values()]
    if pending is not None:
        entries.append(pending[1:])
    return valid_slots(entries)


def load_state(content: Any) -> dict:
    """解析并校验进度内容；任何说不清的地方都按「损坏」处理。"""
    try:
        data = json.loads(content)
        required = {"version", "salt", "owner", "days", "weeks"}
        optional = {"five_star_archive"}
        if not (isinstance(data, dict) and required <= data.keys() <= required | optional
                and type(data["version"]) is int and data["version"] == 1
                and _ref(data["salt"]) and _ref(data["owner"])
                and isinstance(data["days"], dict) and len(data["days"]) <= 14
                and isinstance(data["weeks"], dict) and len(data["weeks"]) <= 12
                and ("five_star_archive" not in data
                     or valid_trial(data["five_star_archive"]))):
            raise ValueError
        for key, day in data["days"].items():
            if date.fromisoformat(key).isoformat() != key or not _valid_day(day):
                raise ValueError
        for key, week in data["weeks"].items():
            if not (_WEEK.fullmatch(key) and isinstance(week, dict)
                    and _count(week.get("tracked"))
                    and ("trial" not in week or valid_trial(week["trial"]))):
                raise ValueError
        return data
    except (KeyError, ValueError, TypeError, AttributeError):
        raise TaskError(_CORRUPT) from None


@contextmanager
def _lock(path: Path):
    """跨进程互斥锁：进程被杀掉时由操作系统自动释放。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise TaskError("已有本地任务在执行。") from None
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise TaskError("已有本地任务在执行。") from None
        try:
            yield
        finally:
            if os.name == "nt":
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                try:
                    import fcntl as _f
                    _f.flock(handle, _f.LOCK_UN)
                except OSError:
                    pass


class TrialSession:
    """一天的实验分配器：给任务层用，只暴露 ``arm_for`` 与 ``record``。"""

    def __init__(self, progress: "Progress", date: str) -> None:
        self.progress = progress
        self.date = date

    @property
    def day(self) -> dict:
        return self.progress.day

    def entries(self) -> List[list]:
        """当日已受理 + 待确认的条目（实验条目才计数）。"""
        items = [list(v) for v in self.day["ratings"].values()]
        pending = self.day.get("pending")
        if pending is not None:
            items.append(list(pending))
        return items

    def arm_for(self, extra: bool) -> str:
        """下一首该评几星（接口要字符串）。"""
        self.progress.check_date()
        if not valid_slots(self.entries()):
            raise TaskError("实验槽位不合法，为避免污染五档对照，本次停止。")
        return str(next_arm(self.progress.salt, self.date,
                            self.day["ratings"], bool(extra)))

    def record(self, work_id, score, extra: bool) -> None:
        """提交成功后落一条已受理的实验条目。"""
        self.progress.check_date()
        ref = fingerprint(self.progress.salt, work_id)
        score = int(score)
        self.day["ratings"][ref] = [ref, score, bool(extra), TRIAL_TAG]
        self.day.pop("pending", None)
        if extra:
            observed = self.day.setdefault("observed", [])
            if ref not in observed:
                observed.append(ref)
            self.day["extra"] = max(self.day["extra"], len(observed))
        if not valid_slots([v[1:] for v in self.day["ratings"].values()]):
            self.day["ratings"].pop(ref, None)
            raise TaskError("实验槽位不合法，为避免污染五档对照，本次停止。")
        self.progress.save()


class Progress:
    """实验进度文件的一层封装。"""

    def __init__(self, path: Path, account: str, data: Optional[dict]) -> None:
        self.path = Path(path)
        self.date = today()
        if not valid_id(account):
            raise TaskError("账号标识缺失，无法隔离评分进度。")
        if data is None:
            salt = secrets.token_bytes(16)
            data = {"version": 1, "salt": salt.hex(),
                    "owner": fingerprint(salt, account), "days": {}, "weeks": {}}
        self.salt = bytes.fromhex(data["salt"])
        if data["owner"] != fingerprint(self.salt, account):
            raise TaskError("登录账号与进度不一致，请检查账号，"
                            "或为不同账号使用独立进度目录。")
        self.data = data
        self.days: Dict[str, dict] = data["days"]
        self.weeks: Dict[str, dict] = data["weeks"]

        cutoff = (self.date - timedelta(days=13)).isoformat()
        for key in list(self.days):
            if key > self.date.isoformat():
                raise TaskError("进度日期晚于当前北京时间，请检查系统时钟。")
            if key < cutoff:
                del self.days[key]
        self.day = self.days.get(self.date.isoformat())

    # ------------------------------------------------------------------
    @classmethod
    @contextmanager
    def open(cls, account: str, path: Optional[Path] = None):
        path = Path(path) if path is not None else default_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _lock(path.with_suffix(".lock")):
            data = load_state(path.read_text(encoding="utf-8")) if path.exists() else None
            yield cls(path, account, data)

    def save(self) -> None:
        payload = json.dumps(self.data, separators=(",", ":"),
                             allow_nan=False).encode()
        tmp = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False)
        try:
            with tmp:
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, self.path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    # ------------------------------------------------------------------
    def check_date(self) -> None:
        if today() != self.date:
            raise TaskError("已跨过北京时间零点，停止使用昨日任务。")

    def ref(self, work) -> str:
        return fingerprint(self.salt, (work or {}).get("id"))

    def begin(self, week: Optional[str] = None) -> TrialSession:
        """开始（或续跑）今天：没有当日条目就建一份空的；拿到合法周次时记到当日。"""
        self.check_date()
        changed = False
        if self.day is None:
            self.day = self.days[self.date.isoformat()] = {
                "ratings": {}, "extra": 0, "observed": []}
            changed = True
        if isinstance(week, str) and _WEEK.fullmatch(week) and self.day.get("week") != week:
            self.day["week"] = week
            changed = True
        if changed:
            self.save()
        return TrialSession(self, self.date.isoformat())

    def settlement_view(self) -> "SettlementView":
        return SettlementView(self)

    def trial_totals(self) -> Optional[dict]:
        return _trial_totals(self.data)

    def remember_week(self, week: str, report: Optional[dict] = None) -> None:
        """记一份周结算；淘汰最旧一周时把它的实验汇总并进归档。"""
        if not _WEEK.fullmatch(str(week)):
            raise TaskError("结算周次格式不对，未记录本次结算。")
        report = dict(report or {})
        report.setdefault("tracked", 0)
        self.weeks[str(week)] = report
        while len(self.weeks) > 12:
            oldest = min(self.weeks, key=lambda w: tuple(map(int, w.split("-"))))
            trial = self.weeks.pop(oldest).get("trial")
            if trial is not None and "partial" in trial:
                self.data["five_star_archive"] = combine_trials(
                    self.data.get("five_star_archive"), trial)
        self.save()

    def submit(self, signer, work, *, extra: bool = False, choose_arm=None) -> bool:
        """先落盘 pending，再发请求；结果不明时保留 pending、绝不重试。

        :param choose_arm: ``callable(extra) -> 星级``；不传时用当日槽位分配器。
        """
        if self.day is None:
            raise TaskError("尚未开始今天的实验进度，本次停止。")
        self.check_date()
        ref = self.ref(work)
        if ref in self.day["ratings"] or self.day.get("pending"):
            raise TaskError("存在重复作品或未确认的提交，已停止评分。")

        session = TrialSession(self, self.date.isoformat())
        if choose_arm is None:
            score = session.arm_for(extra)
        else:
            score = str(choose_arm(bool(extra)))
        pending = [ref, int(score), bool(extra), TRIAL_TAG]
        if not valid_slots([v[1:] for v in self.day["ratings"].values()]
                           + [pending[1:]]):
            raise TaskError("实验槽位不合法，为避免污染五档对照，本次停止。")
        # 落盘 pending **先于**任何网络副作用：请求超时后磁盘上仍留着证据。
        self.day["pending"] = pending
        self.save()

        # 让 signer 真正发出去的档位和 pending 完全一致（不重算成策略分）
        previous = getattr(signer, "score_override", None)
        signer.score_override = lambda _work, _index, _s=str(score): _s
        try:
            accepted = signer.sign(work, is_extra=extra)
        except UncertainSubmission:
            raise  # 保留 pending：这一首可能已经评上，绝不能重试
        except TaskError:
            self.day.pop("pending", None)
            self.save()
            raise
        finally:
            signer.score_override = previous

        self.day.pop("pending", None)
        if accepted:
            self.day["ratings"][ref] = pending
            if extra:
                observed = self.day.setdefault("observed", [])
                if ref not in observed:
                    observed.append(ref)
                self.day["extra"] = max(self.day["extra"], len(observed))
        self.save()
        return bool(accepted)


def _trial_totals(data: dict) -> Optional[dict]:
    """归档加上各周实验汇总，得到五档对照的累计结果。"""
    return combine_trials(data.get("five_star_archive"),
                          *(r.get("trial") for r in data["weeks"].values()))


class SettlementView:
    """给周结算用的只读形状：条目去掉 ref 前缀，旧日子的周次为 None；写回仍落到原文件。"""

    def __init__(self, progress: Optional["Progress"] = None, data: Optional[dict] = None):
        self._progress = progress
        self.salt = progress.salt if progress is not None else bytes.fromhex(data["salt"])
        self.weeks = progress.weeks if progress is not None else data["weeks"]
        self.data = progress.data if progress is not None else data
        raw_days = progress.days if progress is not None else data["days"]
        self.days = {
            key: {**day, "week": day.get("week"),
                  "ratings": {ref: entry[1:] for ref, entry in day["ratings"].items()}}
            for key, day in raw_days.items()}

    @classmethod
    def from_state(cls, data: dict) -> "SettlementView":
        """账本页只读展示用：按文件内容构造，不拿锁、也不校验账号。"""
        return cls(data=data)

    def remember_week(self, week, report=None):
        self._progress.remember_week(week, report)

    def save(self):
        self._progress.save()

    def trial_totals(self):
        return _trial_totals(self.data)
