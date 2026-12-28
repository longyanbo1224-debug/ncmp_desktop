"""实验进度存储的自检：损坏即停、锁互斥、pending 先落盘、结果不明保留 pending。

跑法：``python -m pytest tests/test_trial_progress.py -q``
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from core import trial_progress as tp
from core.experiment import TRIAL_TAG
from core.utils.errors import TaskError, UncertainSubmission


def work(wid=101, name="歌", author="歌手"):
    return {"id": wid, "name": name, "authorName": author}


class _Signer:
    """只记录发出去的档位，不碰网络。"""

    def __init__(self, result=True, error=None):
        self.result = result
        self.error = error
        self.calls = []
        self.score_override = None

    def sign(self, w, is_extra=False):
        self.calls.append((w["id"], is_extra, self.score_override(w, 0)
                           if self.score_override else None))
        if self.error is not None:
            raise self.error
        return self.result


class _Progress(tp.Progress):
    pass


def fresh_progress(tmpdir, account="42"):
    path = Path(tmpdir) / "trial_progress.json"
    ctx = tp.Progress.open(account, path=path)
    progress = ctx.__enter__()
    return ctx, progress, path


class LoadStateTest(unittest.TestCase):
    def test_corrupt_json_raises(self):
        with self.assertRaises(TaskError) as ctx:
            tp.load_state("{not json")
        self.assertIn("进度文件已损坏", str(ctx.exception))

    def test_wrong_shape_raises(self):
        for payload in ("[]", "null", "{}",
                        json.dumps({"version": 2, "salt": "a" * 32, "owner": "b" * 32,
                                    "days": {}, "weeks": {}}),
                        json.dumps({"version": 1, "salt": "a" * 32, "owner": "b" * 32,
                                    "days": {"not-a-date": {}}, "weeks": {}})):
            with self.assertRaises(TaskError):
                tp.load_state(payload)

    def test_slot_imbalance_is_corruption(self):
        salt = "a" * 32
        day = {"ratings": {
                   "c" * 32: ["c" * 32, 1, False, TRIAL_TAG],
                   "d" * 32: ["d" * 32, 1, False, TRIAL_TAG]},
               "extra": 0, "observed": []}
        data = {"version": 1, "salt": salt, "owner": "b" * 32,
                "days": {"2026-01-02": day}, "weeks": {}}
        with self.assertRaises(TaskError):
            tp.load_state(json.dumps(data))


class LockTest(unittest.TestCase):
    def test_second_open_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                with self.assertRaises(TaskError) as err:
                    tp.Progress.open("42", path=path).__enter__()
                self.assertIn("已有本地任务在执行", str(err.exception))
            finally:
                ctx.__exit__(None, None, None)

    def test_lock_released_after_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            progress.begin()  # 先落盘，否则第二次打开会当成新账号生成新 salt
            ctx.__exit__(None, None, None)
            with tp.Progress.open("42", path=path) as again:
                self.assertEqual(again.salt, progress.salt)
            # 锁文件在 Windows 上会留一个残留目录项，测试结束前清掉
            for leftover in (path.with_suffix(".lock"),):
                try:
                    leftover.unlink()
                except OSError:
                    pass


class OwnerTest(unittest.TestCase):
    def test_other_account_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp, "42")
            session = progress.begin()
            session.arm_for(False)
            progress.save()
            ctx.__exit__(None, None, None)
            with self.assertRaises(TaskError) as err:
                tp.Progress.open("43", path=path).__enter__()
            self.assertIn("账号", str(err.exception))


class SessionTest(unittest.TestCase):
    def test_arm_for_returns_str(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                session = progress.begin()
                arm = session.arm_for(False)
                self.assertIsInstance(arm, str)
                self.assertIn(arm, ("1", "2", "3", "4", "5"))
            finally:
                ctx.__exit__(None, None, None)

    def test_record_writes_trial_entry_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                session = progress.begin()
                arm = session.arm_for(False)
                ref = tp.fingerprint(progress.salt, 101)
                session.record(101, arm, False)
                self.assertEqual(progress.day["ratings"][ref], [ref, int(arm), False, TRIAL_TAG])
                progress.save()
            finally:
                ctx.__exit__(None, None, None)
            saved = json.loads(path.read_text(encoding="utf-8"))
            day = saved["days"][progress.date.isoformat()]
            self.assertIn(ref, day["ratings"])

    def test_invalid_slot_raises_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                session = progress.begin()
                # 先把当日填满，再用同一档塞第二条 → 槽位不合法
                for wid in range(1, 6):
                    session.record(wid, session.arm_for(False), False)
                before = dict(progress.day["ratings"])
                with self.assertRaises(TaskError) as err:
                    session.record(999, "1", False)
                self.assertIn("实验槽位不合法", str(err.exception))
                self.assertEqual(progress.day["ratings"], before)
            finally:
                ctx.__exit__(None, None, None)


class SubmitTest(unittest.TestCase):
    def test_pending_written_before_request(self):
        seen = {}

        class Probe(tp.Progress):
            def save(self):
                if self.day is not None and self.day.get("pending"):
                    seen["pending"] = list(self.day["pending"])
                super().save()

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trial_progress.json"
            ctx = tp.Progress.open("42", path=path)
            try:
                progress = ctx.__enter__()
                progress.__class__ = Probe
                progress.begin()
                signer = _Signer(result=True)
                self.assertTrue(progress.submit(signer, work(101), extra=False))
                self.assertIn("pending", seen)
                ref = tp.fingerprint(progress.salt, 101)
                self.assertEqual(seen["pending"], [ref, int(seen["pending"][1]), False, TRIAL_TAG])
                # 请求里发出去的档位必须与落盘的 pending 一致
                self.assertEqual(signer.calls[0][2], str(seen["pending"][1]))
                # 成功后 pending 清掉、写入 ratings
                self.assertIsNone(progress.day.get("pending"))
                self.assertIn(ref, progress.day["ratings"])
            finally:
                ctx.__exit__(None, None, None)

    def test_uncertain_keeps_pending_and_does_not_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                progress.begin()
                signer = _Signer(error=UncertainSubmission("结果不明"))
                with self.assertRaises(UncertainSubmission):
                    progress.submit(signer, work(101), extra=False)
                self.assertEqual(len(signer.calls), 1)
                self.assertIsNotNone(progress.day.get("pending"))
                progress.save()
            finally:
                ctx.__exit__(None, None, None)
            saved = json.loads(path.read_text(encoding="utf-8"))
            day = saved["days"][progress.date.isoformat()]
            self.assertIsNotNone(day.get("pending"))

    def test_uncertain_blocks_next_submit(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                progress.begin()
                with self.assertRaises(UncertainSubmission):
                    progress.submit(_Signer(error=UncertainSubmission("x")), work(101))
                with self.assertRaises(TaskError) as err:
                    progress.submit(_Signer(), work(102))
                self.assertIn("未确认", str(err.exception))
            finally:
                ctx.__exit__(None, None, None)

    def test_task_error_clears_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                progress.begin()
                with self.assertRaises(TaskError):
                    progress.submit(_Signer(error=TaskError("被拒")), work(101))
                self.assertIsNone(progress.day.get("pending"))
            finally:
                ctx.__exit__(None, None, None)

    def test_rejected_submission_keeps_no_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                progress.begin()
                self.assertFalse(progress.submit(_Signer(result=False), work(101)))
                self.assertEqual(progress.day["ratings"], {})
            finally:
                ctx.__exit__(None, None, None)

    def test_choose_arm_override_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                progress.begin()
                signer = _Signer()
                progress.submit(signer, work(101), extra=True, choose_arm=lambda e: "4")
                self.assertEqual(signer.calls[0][2], "4")
            finally:
                ctx.__exit__(None, None, None)


class WeekArchiveTest(unittest.TestCase):
    def test_trial_totals_none_without_weeks(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                progress.begin()
                self.assertIsNone(progress.trial_totals())
            finally:
                ctx.__exit__(None, None, None)

    def test_evicted_week_folds_into_archive(self):
        from core.experiment import empty_trial
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                progress.begin()
                for i in range(1, 14):
                    trial = empty_trial()
                    trial["unmatched"] = 20 * i
                    progress.remember_week(f"{i}-1", {"trial": trial})
                self.assertLessEqual(len(progress.weeks), 12)
                self.assertIn("five_star_archive", progress.data)
                archive = progress.data["five_star_archive"]
                self.assertEqual(archive["unmatched"], 20 * 1)
                self.assertEqual(progress.trial_totals()["unmatched"],
                                 20 * sum(range(1, 14)))
            finally:
                ctx.__exit__(None, None, None)

    def test_bad_week_key_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, _ = fresh_progress(tmp)
            try:
                progress.begin()
                with self.assertRaises(TaskError):
                    progress.remember_week("not-a-week")
            finally:
                ctx.__exit__(None, None, None)


class WeekTagTest(unittest.TestCase):
    """当日条目记下「期-周」，周结算核对才有东西可对。"""

    def _saved_day(self, progress, path):
        progress.save()
        saved = json.loads(path.read_text(encoding="utf-8"))
        return saved["days"][progress.date.isoformat()]

    def test_begin_records_week(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                progress.begin("7-2")
                day = self._saved_day(progress, path)
            finally:
                ctx.__exit__(None, None, None)
            self.assertEqual(day["week"], "7-2")

    def test_begin_without_week_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                progress.begin()
                day = self._saved_day(progress, path)
            finally:
                ctx.__exit__(None, None, None)
            self.assertNotIn("week", day)
            # 没记周次的旧格式文件照样能读回来
            self.assertEqual(tp.load_state(path.read_text(encoding="utf-8")),
                             json.loads(path.read_text(encoding="utf-8")))

    def test_bad_week_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                progress.begin("not-a-week")
                day = self._saved_day(progress, path)
            finally:
                ctx.__exit__(None, None, None)
            self.assertNotIn("week", day)

    def test_bad_week_in_file_is_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                progress.begin("7-2")
                progress.save()
            finally:
                ctx.__exit__(None, None, None)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["days"][progress.date.isoformat()]["week"] = "7"
            with self.assertRaises(TaskError):
                tp.load_state(json.dumps(data))

    def test_view_strips_ref_and_keeps_week(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                session = progress.begin("7-2")
                session.record(101, session.arm_for(False), False)
                progress.save()
                view = tp.SettlementView.from_state(
                    tp.load_state(path.read_text(encoding="utf-8")))
            finally:
                ctx.__exit__(None, None, None)
            today = view.days[progress.date.isoformat()]
            self.assertEqual(today["week"], "7-2")
            ref = tp.fingerprint(progress.salt, 101)
            self.assertEqual(today["ratings"][ref][2], TRIAL_TAG)
            self.assertEqual(len(today["ratings"][ref]), 3)

    def test_view_marks_day_without_week(self):
        salt = "a" * 32
        data = {"version": 1, "salt": salt, "owner": tp.fingerprint(bytes.fromhex(salt), "42"),
                "days": {"2026-01-01": {"ratings": {}, "extra": 0, "observed": []}},
                "weeks": {}}
        view = tp.SettlementView.from_state(tp.load_state(json.dumps(data)))
        self.assertIsNone(view.days["2026-01-01"]["week"])

    def test_from_state_totals_match_progress(self):
        from core.experiment import empty_trial
        with tempfile.TemporaryDirectory() as tmp:
            ctx, progress, path = fresh_progress(tmp)
            try:
                progress.begin("7-2")
                trial = empty_trial()
                trial["unmatched"] = 20
                progress.remember_week("7-1", {"trial": trial})
                view = tp.SettlementView.from_state(
                    tp.load_state(path.read_text(encoding="utf-8")))
            finally:
                ctx.__exit__(None, None, None)
            self.assertEqual(view.trial_totals(), progress.trial_totals())


if __name__ == "__main__":
    unittest.main()
