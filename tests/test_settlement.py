"""周结算核对：命中匹配、分组、五档对照累计与 update_weekly 的六条文案分支。"""

import json
import os
import unittest
from unittest.mock import Mock, call, patch

from core.evaluation import valid_report
from core.progress import Progress
from core.settlement import (format_week, update_weekly, weekly_summary,
                             _linked_groups, _linked_hits, _replay, _week_before,
                             _work_key)
from core.utils.errors import TaskError


def stats(count=5, hits=2):
    return {"evaluateCount": count, "accurateCount": hits, "basicIntegral": 8,
            "accuracyIntegral": 2 * hits, "accurateRate": 0}


def work(key, score, mean):
    return {"work": {"id": key, "name": "never-persist-this-title"}, "score": score,
            "avgScore": mean, "accuracyIntegral": 0}


class SettlementTests(unittest.TestCase):
    def setUp(self):
        self.progress = Progress(None, 7, None)
        self.progress.save = Mock()
        self.progress.days["day"] = {"week": "9-4", "ratings": {
            self.progress.ref({"id": i}): [star, i > 2]
            for i, star in enumerate((3, 4, 4, 3, 4), 1)
        }}
        self.progress.days["other"] = {"week": "10-1", "ratings": {"ignored": [1, True]}}
        self.section = "MMD-1234567890123-9-4"
        self.report = {
            "period": 9, "week": 4, "evaluation": stats(), "sectionPeriod": self.section,
            "accurateWorks": [work(1, 3.0, 3.1), work(3, 4.0, 3.5)],
            "top3": [work(1, 0, 3.1), work(2, 0, 3.2), work(7, 0, 3.9)],
        }
        self.reader = Mock()
        self.reader.read.side_effect = [{"sectionPeriod": self.section}, self.report]
        self.reader.codes = {}
        self.logger = Mock()
        self.notify = Mock()
        self.config = {"weekly_report": True}

    def summarize(self):
        return weekly_summary(self.progress, "9-4", self.report)

    def update(self):
        update_weekly(self.reader, self.progress, "10-1", self.logger, self.config, self.notify)

    # ---- 基础工具 ----
    def test_week_before_rolls_over_period(self):
        self.assertEqual(_week_before("10-1"), "9-4")
        self.assertEqual(_week_before("10-2"), "10-1")
        self.assertEqual(_week_before("9-4"), "9-3")

    def test_work_key_needs_a_valid_work_id(self):
        self.assertEqual(_work_key({"work": {"id": 5}}, self.progress.salt),
                         _work_key({"work": {"id": "5"}}, self.progress.salt))
        for bad in (None, {}, {"work": None}, {"work": {"id": None}},
                    {"work": {"id": ""}}, {"work": {"id": "null"}},
                    {"work": {"id": True}}, "x"):
            with self.subTest(bad=bad):
                self.assertIsNone(_work_key(bad, self.progress.salt))

    def test_linked_groups_counts_stars_and_tasks(self):
        ratings = {"a": [3, False], "b": [3, True], "c": [4, False]}
        groups = _linked_groups(ratings, {"a", "c"})
        self.assertEqual(groups, {"3": [1, 2], "daily": [2, 2], "extra": [0, 1], "4": [1, 1]})

    def test_replay_skips_own_star_and_conflicting_means(self):
        salt = self.progress.salt
        ratings = {self.progress.ref({"id": i}): [star, False]
                   for i, star in ((1, 3), (2, 4), (3, 3))}
        groups = _linked_groups(ratings, set())
        report = {"accurateWorks": [], "top3": [
            work(1, 3, 4.2), work(2, 4, 4.1), work(3, 3, 3.6)]}
        # 作品1 自己就是 3 星 → 跳过；作品2（本地 4 星）均分 4.1 → 4 星命中；
        # 作品3（本地 3 星）均分 3.6 → 4 星命中、3 星跳过
        replay = _replay(report, ratings, salt, groups)
        self.assertEqual(replay["4"], [2, 3])
        # 3 星：作品1、3 自己的星级被跳过；作品2 差 1.1 → 可判断但不命中
        self.assertEqual(replay["3"], [0, 3])
        # 同一作品给出两个不同均分 → 冲突，保持 unknown
        report["top3"] = [work(2, 4, 4.1), work(2, 4, 2.1)]
        self.assertEqual(_replay(report, ratings, salt, groups)["4"], [0, 1])

    # ---- weekly_summary ----
    def test_linked_groups_and_selected_means_do_not_double_count_or_resolve_ties(self):
        result = self.summarize()
        self.assertEqual(result["accuracyIntegral"], 4)
        self.assertEqual(result["groups"],
                         {"3": [1, 2], "4": [1, 3], "daily": [1, 2], "extra": [1, 3]})
        self.assertEqual(result["replay"],
                         {"1": [0, 3], "2": [0, 3], "3": [2, 3], "4": [1, 4], "5": [0, 3]})
        self.assertTrue(valid_report(result))
        self.assertNotIn("never-persist", json.dumps(result) + format_week("9-4", result))
        self.assertNotIn("avgScore", json.dumps(result))
        self.report["top3"].append(work(2, 0, 3.9))
        self.assertEqual(self.summarize()["replay"]["3"], [1, 2])

    def test_linked_hits_returns_none_on_conflict(self):
        ratings = {self.progress.ref({"id": 1}): [3, False],
                   self.progress.ref({"id": 2}): [4, False]}
        counts = {"evaluateCount": 5, "accurateCount": 2}
        good = {"accurateWorks": [work(1, 3, 3.1), work(2, 4, 4.1)]}
        matched = _linked_hits(good, ratings, self.progress.salt, counts)
        self.assertEqual(matched, set(ratings))
        # 列表长度与 accurateCount 不符
        self.assertIsNone(_linked_hits({**good, "accurateWorks": good["accurateWorks"][:1]},
                                       ratings, self.progress.salt, counts))
        self.assertIsNone(_linked_hits({"accurateWorks": None}, ratings,
                                       self.progress.salt, counts))
        # 重复作品
        self.assertIsNone(_linked_hits({"accurateWorks": [work(1, 3, 3.1)] * 2},
                                       ratings, self.progress.salt, counts))
        # 缺作品 id / 非法分数 / 与本地星级冲突
        self.assertIsNone(_linked_hits({"accurateWorks": [work(1, 3, 3.1), work(None, 4, 4.1)]},
                                       ratings, self.progress.salt, counts))
        self.assertIsNone(_linked_hits({"accurateWorks": [work(1, 3, 3.1), work(2, 6, 4.1)]},
                                       ratings, self.progress.salt, counts))
        self.assertIsNone(_linked_hits({"accurateWorks": [work(1, 3, 3.1), work(2, 3, 4.1)]},
                                       ratings, self.progress.salt, counts))
        # 未追踪的命中数超过平台未评数
        many = {"accurateWorks": [work(1, 3, 3.1), work(9, 4, 4.1)]}
        self.assertIsNone(_linked_hits(many, ratings, self.progress.salt,
                                       {"evaluateCount": 2, "accurateCount": 2}))

    def test_unmatched_hits_manual_activity_or_repeated_works_only_allow_overall_counts(self):
        for hits in (None, [], [work(1, 3, 3.1)] * 2, [work(1, 3, 3.1), work(8, 4, 4.1)],
                     [work(1, 4, 3.1), work(3, 4, 4.1)], [None, {}]):
            with self.subTest(hits=hits):
                self.report["accurateWorks"] = hits
                self.assertNotIn("groups", self.summarize())
        self.report["accurateWorks"] = [work(1, 3, 3.1), work(3, 4, 4.1)]
        self.report["evaluation"] = stats(6, 2)
        partial = self.summarize()
        self.assertEqual(partial["tracked"], 5)
        self.assertNotIn("replay", partial)
        self.assertIn("无法完整匹配", format_week("9-4", partial))
        self.progress.days["another"] = {"week": "9-4", "ratings": {
            self.progress.ref({"id": 1}): [3, False]}}
        self.assertNotIn("groups", self.summarize())

    def test_invalid_counts_are_not_reported_as_zero(self):
        for data in (None, {}, stats(2, 3), stats(-1, 0), stats(2, True), stats(2.0, 1)):
            with self.subTest(data=data), self.assertRaises(TaskError):
                self.report["evaluation"] = data
                self.summarize()

    def test_trial_totals_are_kept_and_accumulated(self):
        trial = {"daily": {arm: [0, 1] for arm in ("1", "2", "3", "4", "5")},
                 "extra": {arm: [0, 3] for arm in ("1", "2", "3", "4", "5")},
                 "unmatched": 0, "partial": 0}
        report = {**stats(20, 0), "tracked": 20, "trial": trial}
        self.progress.remember_week("9-4", report)
        self.assertEqual(self.progress.trial_totals(), trial)
        # cumulative 与本周 trial 不同才会追加「五档对照累计」段落
        other = {**trial, "daily": {arm: [0, 2] for arm in ("1", "2", "3", "4", "5")},
                 "extra": {arm: [0, 6] for arm in ("1", "2", "3", "4", "5")}}
        self.assertIn("五档对照累计", format_week("9-4", report, other))
        self.assertNotIn("五档对照累计", format_week("9-4", report, trial))

    # ---- 五档对照的当日记录来自 trial_progress.json ----
    def _trial_state(self, days):
        from core import trial_progress as tp
        salt = self.progress.salt
        return {"version": 1, "salt": salt.hex(),
                "owner": tp.fingerprint(salt, "7"), "days": days, "weeks": {}}

    def _full_day(self, key, week=None):
        from core.experiment import TRIAL_TAG
        from core import trial_progress as tp
        salt = self.progress.salt
        ratings = {}
        for arm in (1, 2, 3, 4, 5):
            ref = tp.fingerprint(salt, arm)
            ratings[ref] = [ref, arm, False, TRIAL_TAG]
            for n in range(3):
                extra_key = arm * 100 + n
                ref = tp.fingerprint(salt, extra_key)
                ratings[ref] = [ref, arm, True, TRIAL_TAG]
        day = {"ratings": ratings, "extra": 0, "observed": []}
        if week:
            day["week"] = week
        return key, day

    def _summarize_view(self, days):
        from core import trial_progress as tp
        view = tp.SettlementView.from_state(tp.load_state(json.dumps(
            self._trial_state(dict(days)))))
        report = dict(self.report, evaluation=stats(20, 0), accurateWorks=[])
        return view, weekly_summary(view, "9-4", report)

    def test_weekly_summary_reads_the_week_from_the_trial_view(self):
        _, summary = self._summarize_view([self._full_day("2026-01-01", "9-4")])
        self.assertEqual(summary["tracked"], 20)
        self.assertEqual(summary["trial"]["unmatched"], 0)
        self.assertEqual(summary["groups"]["1"], [0, 4])
        self.assertTrue(valid_report(summary))

    def test_day_without_week_is_not_counted(self):
        days = [self._full_day("2026-01-01", "9-4"),
                self._full_day("2026-01-02")]  # 升级前记下的日子没有周次
        view, summary = self._summarize_view(days)
        self.assertIsNone(view.days["2026-01-02"]["week"])
        self.assertEqual(summary["tracked"], 20)
        self.assertEqual(summary["groups"]["1"], [0, 4])

    # ---- update_weekly 六条文案分支 ----
    def test_branch_1_missing_settlement_week(self):
        # 「评分已核对，但未能读取结算周次。」
        self.reader.read.side_effect = [None]
        self.reader.codes = {"latest": "error"}
        with self.assertRaises(TaskError) as ctx:
            self.update()
        self.assertEqual(str(ctx.exception), "评分已核对，但未能读取结算周次。")

    def test_branch_2_no_settlement_yet_only_warns(self):
        # 「上一周尚无可核对的结算结果，下次运行时再查。」
        self.reader.read.side_effect = [{}]
        self.update()
        self.logger.warning.assert_called_once_with("上一周尚无可核对的结算结果，下次运行时再查。")
        self.assertFalse(self.progress.weeks)

    def test_branch_3_wrong_period_or_week(self):
        # 「评分已核对，但周报期号或周次不符，未保存错误数据。」
        self.reader.read.side_effect = [{"sectionPeriod": self.section}, dict(self.report, period=8)]
        with self.assertRaises(TaskError) as ctx:
            self.update()
        self.assertEqual(str(ctx.exception), "评分已核对，但周报期号或周次不符，未保存错误数据。")

    def test_branch_4_saved_record_changed(self):
        # 「已保存的记录发生变化，无法重新核对上周对照，已保留原周报。」
        previous = {**stats(), "tracked": 5,
                    "trial": {"daily": {}, "extra": {}, "unmatched": 1, "partial": 0}}
        self.progress.weeks["9-4"] = previous
        self.reader.read.side_effect = [{"sectionPeriod": self.section}, self.report]
        with self.assertRaises(TaskError) as ctx:
            self.update()
        self.assertEqual(str(ctx.exception),
                         "已保存的记录发生变化，无法重新核对上周对照，已保留原周报。")
        self.assertEqual(self.progress.weeks["9-4"], previous)

    def test_branch_5_mail_failure(self):
        # 「评分及周报已核对，但周报邮件未发送成功。」
        self.notify.send_notification.return_value = False
        with self.assertRaises(TaskError) as ctx:
            self.update()
        self.assertEqual(str(ctx.exception), "评分及周报已核对，但周报邮件未发送成功。")
        self.assertNotIn("notified", self.progress.weeks["9-4"])

    def test_branch_6_invalid_weekly_counts(self):
        # 「周报缺少可信的结算数据。」
        self.reader.read.side_effect = [
            {"sectionPeriod": self.section},
            dict(self.report, evaluation=stats(2, 3))]
        with self.assertRaises(TaskError) as ctx:
            self.update()
        self.assertEqual(str(ctx.exception), "周报缺少可信的结算数据。")

    # ---- 正常路径 ----
    def test_period_rollover_single_fetch_single_email_private_logs(self):
        with patch.dict(os.environ, GITHUB_ACTIONS="true"):
            self.update()
            self.update()
        self.assertEqual(self.reader.read.call_args_list,
                         [call("latest"), call("week", self.section)])
        self.notify.send_notification.assert_called_once()
        self.assertIn("精准判断 2/5", self.notify.send_notification.call_args.args[1])
        self.assertNotIn("精准判断", str(self.logger.mock_calls))
        self.assertTrue(self.progress.weeks["9-4"]["notified"])

    def test_mail_is_optional_and_failure_can_retry_from_saved_week(self):
        self.config["weekly_report"] = False
        self.update()
        self.notify.send_notification.assert_not_called()
        self.config["weekly_report"] = True
        self.notify.send_notification.side_effect = [False, True]
        with self.assertRaises(TaskError):
            self.update()
        self.assertNotIn("notified", self.progress.weeks["9-4"])
        self.update()
        self.assertTrue(self.progress.weeks["9-4"]["notified"])
        self.assertEqual(self.reader.read.call_count, 2)

    def test_late_settlement_rechecked_and_wrong_period_rejected(self):
        self.reader.read.side_effect = [{}, {"sectionPeriod": self.section[:-1] + "3"},
                                        {"sectionPeriod": self.section}, dict(self.report, period=8)]
        self.update()
        self.update()
        with self.assertRaises(TaskError):
            self.update()
        self.assertFalse(self.progress.weeks)
        self.notify.send_notification.assert_not_called()

    def test_notified_flag_is_carried_over_on_refresh(self):
        # 凑满一天的 5 基础 + 15 额外对照；命中清单为空 → matched 为 None → unmatched
        ratings = {}
        for arm in (1, 2, 3, 4, 5):
            ratings[self.progress.ref({"id": arm})] = [arm, False, "v5"]
            for n in range(3):
                ratings[self.progress.ref({"id": arm * 100 + n})] = [arm, True, "v5"]
        self.progress.days = {"day": {"week": "9-4", "ratings": ratings}}
        report = dict(self.report, evaluation=stats(20, 0), accurateWorks=[])
        summary = weekly_summary(self.progress, "9-4", report)
        # accurateCount=0 且清单为空 → matched 为空集合，20 首全部计入对照
        self.assertEqual(summary["trial"]["unmatched"], 0)
        self.assertEqual(summary["groups"]["1"], [0, 4])
        self.progress.weeks["9-4"] = {**summary, "notified": True}
        self.reader.read.side_effect = [{"sectionPeriod": self.section}, report]
        self.update()
        self.assertTrue(self.progress.weeks["9-4"]["notified"])
        self.notify.send_notification.assert_not_called()


if __name__ == "__main__":
    unittest.main()
