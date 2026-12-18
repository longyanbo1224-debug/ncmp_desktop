from typing import Dict, List, Optional, Tuple
from .. import scoring
from ..experiment import valid_slots
from ..signer import Signer
from ..utils.errors import TaskError
from ..validators.rows import checked_snapshot_data
from .base import BaseTask

#: 实验槽位不合法时的统一文案
_TRIAL_SLOT_ERROR = "实验槽位不合法，为避免污染五档对照，本次停止。"


def check_trial_slots(trial) -> None:
    """提交前校验当日已分配的实验槽位。

    ``trial`` 只需提供 ``arm_for`` / ``record``；若它额外提供 ``entries()``
    （桌面端 :class:`~core.trial_progress.TrialSession` 就提供），就在这里先验一次，
    不合法就一首都不提交。
    """
    entries = getattr(trial, "entries", None)
    if callable(entries) and not valid_slots(entries()):
        raise TaskError(_TRIAL_SLOT_ERROR)

#: 规则字段缺失时的兜底值（沿用旧版硬编码，保证老行为不变）
_FALLBACK_BASIC_POINTS = 8
_FALLBACK_EXTRA_POINTS = 1
_FALLBACK_MAX_EXTRA_SCORE = 15
#: 额外任务每天最多评几首的硬上限：再多服务端也不收
_HARD_EXTRA_CAP = 15
#: 非「完整额外任务」模式下的上限（沿用旧版）
_LITE_EXTRA_CAP = 7


def _as_int(value, default: int) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    return result if result > 0 else default


class DailySnapshot:
    """一次 ``daily/task/get`` 的校验结果。

    旧版只取 ``count`` / ``completedCount`` 两个数字就开始评分，行级数据从不
    检查。这里把「验货」提前到提交之前，并且把当天到底能评几首额外任务
    **从服务端给的计分规则里算出来**，而不是撞到「没有更多」才知道。
    """

    __slots__ = ("task_id", "count", "completed", "rows",
                 "points", "extra_points", "extra_limit")

    def __init__(self, task_id, count: int, completed: int, rows: List[dict],
                 points: int, extra_points: int, extra_limit: int):
        self.task_id = task_id
        self.count = count
        self.completed = completed
        self.rows = rows
        self.points = points
        self.extra_points = extra_points
        self.extra_limit = extra_limit

    @property
    def done(self) -> bool:
        """服务端是否认为今天的基础任务已经评完。"""
        return self.count == self.completed

    @property
    def data(self) -> Dict:
        """兼容旧调用方：``_process_tasks(task_data)`` 仍然按 dict 取值。"""
        return {
            "id": self.task_id,
            "count": self.count,
            "completedCount": self.completed,
            "works": self.rows,
        }

    def confirms(self, other: "DailySnapshot") -> bool:
        """两次快照是否描述同一个任务的同一份状态。

        用来判断「写入结果不明」之后重新拉的那一份，是不是服务端真的把这次
        评分记下来了——只有任务 id、总数、计分规则和作品集合全都对得上，
        才算确认。
        """
        if other is None:
            return False
        if str(self.task_id) != str(other.task_id):
            return False
        if (self.count, self.points, self.extra_points, self.extra_limit) != (
                other.count, other.points, other.extra_points, other.extra_limit):
            return False
        mine = sorted(str((r.get("work") or {}).get("id")) for r in self.rows)
        theirs = sorted(str((r.get("work") or {}).get("id")) for r in other.rows)
        return mine == theirs

    @classmethod
    def from_data(cls, data) -> "DailySnapshot":
        """校验并构造快照。任何说不清的数据都抛 :class:`TaskError`。"""
        rows = checked_snapshot_data(data)
        if not isinstance(data, dict):
            raise TaskError("服务端返回的每日任务数据不是对象")

        task_id = data.get("id")
        if task_id is None or not str(task_id).strip():
            raise TaskError("服务端返回的每日任务缺少任务 id，"
                            "为避免评错或重复评分，今天先不提交任何评分。")

        count = _as_int(data.get("count"), 0)
        completed = _as_int(data.get("completedCount"), 0)

        # 当天的计分规则：基础任务给多少分、额外每首给多少分、额外最多给多少分。
        # 有了它就能直接算出「今天还能评几首额外」，不用撞墙。
        limits = data.get("dailyTaskScoreLimit")
        if not isinstance(limits, dict):
            limits = {}
        points = _as_int(limits.get("dailyBasicTaskScore"),
                         _as_int(data.get("integral"), _FALLBACK_BASIC_POINTS))
        extra_points = _as_int(limits.get("dailyExtendEvaluateScore"),
                               _FALLBACK_EXTRA_POINTS)
        max_extra_score = _as_int(limits.get("dailyMaxExtendEvaluateScore"),
                                  _FALLBACK_MAX_EXTRA_SCORE)
        extra_limit = max(0, max_extra_score // extra_points) if extra_points else 0

        return cls(task_id, count, completed, rows,
                   points, extra_points, extra_limit)

    def extra_cap(self, full: bool) -> int:
        """今天额外任务能评几首。

        规则算出的额度优先（服务端说多少就是多少），再套上本地两个上限：
        「完整额外任务」开关决定要不要跑满，以及旧版的硬上限。
        """
        cap = self.extra_limit if self.extra_limit > 0 else _HARD_EXTRA_CAP
        return min(cap, _HARD_EXTRA_CAP) if full else min(cap, _LITE_EXTRA_CAP)


class DailyTask(BaseTask):
    def __init__(self, session, logger, config, on_progress=None, cancel_event=None,
                 on_note=None, ledger=None, account="", trial=None):
        super().__init__(session, logger, config)
        self.on_progress = on_progress
        self.cancel_event = cancel_event
        # callback(work, score, note)：批注提交后回调界面
        self.on_note = on_note
        # 本地评分账本与账号：重跑时跳过已确认收下的评分
        self.ledger = ledger
        self.account = account
        #: 实验槽位分配器（可选）：提供 ``arm_for(extra)`` 与 ``record(work_id, score, extra)``。
        #: 为 None 时行为与升级前完全一致。
        self.trial = trial
        self.api = {
            "task_data": "https://interface.music.163.com/api/music/partner/daily/task/get"
        }
        #: 最近一次通过硬校验的快照（含从计分规则算出的额外额度）
        self.last_snapshot: Optional[DailySnapshot] = None
    def execute(self) -> bool:
        try:
            complete, task_data = self._get_daily_tasks()
            if not complete:
                self._process_tasks(task_data)
            return True
        except Exception as e:
            self.logger.error(f"执行每日任务失败: {str(e)}")
            return False
    def _get_daily_tasks(self) -> Tuple[bool, Dict]:
        """获取每日任务。

        拿到响应先过一遍 :class:`DailySnapshot` 的硬校验：行级数据说不清
        （缺 id / id 重复 / 完成状态不是布尔 / 待评行缺歌名）就在**提交任何
        一首之前**抛 :class:`TaskError` 中止本轮，而不是评到一半才炸。

        返回值仍是 ``(complete, task_data)``，保持旧调用方兼容；校验结果和
        从计分规则算出的额外额度挂在 ``self.last_snapshot`` 上。
        """
        response = self.session.get(url=self.api["task_data"]).json()
        task_data = response.get("data", {})

        snapshot = DailySnapshot.from_data(task_data)
        self.last_snapshot = snapshot
        count, completed_count = snapshot.count, snapshot.completed
        today_task = f"[{completed_count}/{count}]"
        complete = snapshot.done

        self.logger.info(f'今日任务：{"已完成" if complete else "未完成"}{today_task}')
        return complete, snapshot.data
    def _process_tasks(self, task_data: Dict) -> None:
        """处理未完成的任务。

        直接调用（未经 ``_get_daily_tasks``）时在这里补一次硬校验：旧调用方和
        测试都走这条路，不能让它绕过验货。
        """
        checked_snapshot_data(task_data)
        self.logger.info("开始评分...")
        works = task_data.get("works", [])
        # 有合法分数就说明已经评过：服务端的 completed 标记偶尔滞后。
        # 用 clean_score：数字 0 / "null" / "0.0" 都不算分数，避免把待评歌
        # 误判成已评（手机端 v1.2.4 踩过这个坑）。
        def rated(task: Dict) -> bool:
            return (bool(task.get("completed"))
                    or bool(scoring.clean_score(task.get("score"))))
        # 只统计待评分的作品，避免「已评分作品计入 total 但不会推进 done」导致进度条不动
        pending_works = [task for task in works if not rated(task)]
        total = len(pending_works)
        if total <= 0:
            self.logger.info("没有待评分作品")
            return
        trial = getattr(self, "trial", None)
        override = None
        if trial is not None:
            check_trial_slots(trial)

            def override(work, index, _t=trial):
                return str(_t.arm_for(False))
        signer = Signer(
            self.session, task_data["id"], self.logger, self.config,
            on_progress=self.on_progress,
            cancel_event=self.cancel_event,
            total=total,
            on_note=self.on_note,
            ledger=self.ledger,
            account=self.account,
            score_override=override,
        )
        self._emit_progress(0, total)

        #: 2/4 混合策略按今日第几首交替：已评过的占位跳过，成功一首才前进一位。
        score_index = sum(1 for task in works if rated(task))
        for task in works:
            work = task["work"]
            if rated(task):
                score_text = scoring.clean_score(task.get("score")) or "?"
                self.logger.info(f'{work["name"]}「{work["authorName"]}」已有评分：{score_text}分')
            else:
                try:
                    if signer.sign(work, score_index=score_index):
                        if trial is not None:
                            trial.record(work.get("id"), signer.last_score, False)
                        score_index += 1
                except Exception as e:
                    # 今天没有更多可评的歌了：这是完成信号，不是异常
                    if "没有更多" in str(e):
                        self.logger.info("今日已没有更多可评定歌曲，停止基础评分")
                        break
                    raise

    def _emit_progress(self, done: int, total: int,
                       song: str = "", score: str = "") -> None:
        """发出进度回调；回调异常不影响任务主流程。"""
        if not self.on_progress:
            return
        try:
            self.on_progress(done, total, song, score)
        except Exception as e:
            self.logger.debug(f"on_progress 回调异常: {e}")
