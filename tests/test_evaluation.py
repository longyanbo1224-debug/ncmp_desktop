"""离线评估：valid_report 的每条一致性规则、aggregate 的上下界、CSV 导入。"""

import io
import unittest

from core.evaluation import (aggregate, format_results, format_trial, ratio,
                             read_csv, valid_counts, valid_report)


def stats(count=5, hits=2):
    return {"evaluateCount": count, "accurateCount": hits, "basicIntegral": 8,
            "accuracyIntegral": 2 * hits}


def full_trial(days=1):
    arms = ("1", "2", "3", "4", "5")
    return {"daily": {arm: [0, days] for arm in arms},
            "extra": {arm: [0, 3 * days] for arm in arms},
            "unmatched": 0, "partial": 0}


class ValidCountsTests(unittest.TestCase):
    def test_shape_and_bound(self):
        self.assertTrue(valid_counts(stats()))
        for bad in (None, {}, [], "x", stats(2, 3), stats(-1, 0), stats(2, True),
                    stats(2.0, 1), {**stats(), "basicIntegral": "8"},
                    {k: v for k, v in stats().items() if k != "accuracyIntegral"}):
            with self.subTest(bad=bad):
                self.assertFalse(valid_counts(bad))


class ValidReportTests(unittest.TestCase):
    def test_minimal_counts_only_report_is_valid(self):
        self.assertTrue(valid_report(stats()))

    def test_replay_without_groups_is_rejected(self):
        self.assertFalse(valid_report({**stats(), "replay": {"3": [1, 2]}}))

    def test_groups_must_be_labeled_and_paired(self):
        for groups in ({"9": [0, 0]}, {"3": [1]}, {"3": [2, 1]}, {"3": ["1", 1]},
                       {"3": [True, 1]}, {"3": [-1, 1]}, {"3": [0, 1, 2]}, [1, 2]):
            with self.subTest(groups=groups):
                self.assertFalse(valid_report({**stats(), "groups": groups}))

    def test_group_sums_must_equal_report_totals(self):
        # hits > accurateCount / size > evaluateCount
        self.assertFalse(valid_report({**stats(5, 2), "groups": {"3": [3, 3], "4": [0, 2]}}))
        self.assertFalse(valid_report({**stats(5, 2), "groups": {"3": [1, 6], "4": [1, 0]}}))
        # 星级分组与任务分组都必须对上
        self.assertFalse(valid_report({**stats(5, 2), "groups": {"3": [1, 2], "4": [1, 3]}}))
        self.assertTrue(valid_report({
            **stats(5, 2),
            "groups": {"3": [1, 2], "4": [1, 3], "daily": [1, 2], "extra": [1, 3]}}))

    def test_trial_hits_cannot_exceed_accurate_count(self):
        trial = full_trial()
        for arm in ("1", "2"):
            trial["daily"][arm] = [1, 1]
            trial["extra"][arm] = [1, 3]
        # trial 内命中 4 首
        self.assertFalse(valid_report({**stats(20, 2), "tracked": 20, "trial": trial}))
        self.assertTrue(valid_report({**stats(20, 4), "tracked": 20, "trial": trial}))

    def test_trial_size_plus_unmatched_plus_partial_cannot_exceed_tracked(self):
        trial = full_trial(1)
        trial["unmatched"] = 20
        self.assertFalse(valid_report({**stats(20, 0), "tracked": 20, "trial": trial}))
        trial = full_trial(1)
        trial["partial"] = 1
        self.assertFalse(valid_report({**stats(20, 0), "tracked": 20, "trial": trial}))
        self.assertTrue(valid_report({**stats(20, 0), "tracked": 21, "trial": trial}))

    def test_trial_misses_cannot_exceed_untracked_works(self):
        # size - hits > evaluateCount - accurateCount
        trial = full_trial(1)   # size 20, hits 0
        self.assertFalse(valid_report({**stats(20, 20), "tracked": 20, "trial": trial}))
        self.assertTrue(valid_report({**stats(20, 0), "tracked": 20, "trial": trial}))

    def test_groups_and_trial_must_be_consistent_per_key(self):
        trial = full_trial(1)
        for arm in ("1", "2"):
            trial["daily"][arm] = [1, 1]
            trial["extra"][arm] = [1, 3]
        base = {**stats(20, 4), "tracked": 20, "trial": trial}
        groups = {"1": [2, 4], "2": [2, 4], "3": [0, 4], "4": [0, 4], "5": [0, 4],
                  "daily": [2, 5], "extra": [2, 15]}
        self.assertTrue(valid_report({**base, "groups": groups}))

        def with_arm(pair):
            return {**base, "groups": {**groups, "1": pair}}

        self.assertFalse(valid_report(with_arm([0, 4])))   # hits - sub[0] < 0
        self.assertFalse(valid_report(with_arm([1, 4])))   # hits - sub[0] < 0
        self.assertFalse(valid_report(with_arm([3, 4])))   # hits - sub[0] > count - sub[1]
        self.assertFalse(valid_report(with_arm([2, 3])))   # 星级分组总数对不上
        self.assertFalse(valid_report(with_arm([2, 5])))   # 星级分组总数对不上

    def test_replay_pair_must_sit_between_groups_and_report(self):
        groups = {"3": [1, 2], "4": [1, 3], "daily": [1, 2], "extra": [1, 3]}
        base = {**stats(5, 2), "groups": groups}
        self.assertTrue(valid_report({**base, "replay": {"3": [1, 2], "4": [2, 4]}}))
        # pair[0] - hits < 0
        self.assertFalse(valid_report({**base, "replay": {"3": [0, 2]}}))
        # pair[0] - hits > pair[1] - known
        self.assertFalse(valid_report({**base, "replay": {"3": [3, 2]}}))
        # pair[1] > evaluateCount
        self.assertFalse(valid_report({**base, "replay": {"4": [1, 6]}}))
        # 未知星级 / 非法对
        self.assertFalse(valid_report({**base, "replay": {"6": [1, 2]}}))
        self.assertFalse(valid_report({**base, "replay": {"3": [1]}}))
        self.assertFalse(valid_report({**base, "replay": [1, 2]}))

    def test_tracked_type_is_enforced_when_trial_present(self):
        self.assertFalse(valid_report({**stats(20, 0), "trial": full_trial(1), "tracked": "20"}))
        self.assertFalse(valid_report({**stats(20, 0), "trial": {"daily": {}}}))


class AggregateTests(unittest.TestCase):
    header = ("期,周,评定数,精准数,评定基础分,评定质量分,3星精准数,3星评定数,4星精准数,4星评定数,"
              "基础精准数,基础评定数,额外精准数,额外评定数\n")
    first = "5,1,1,1,0,2,1,1,0,0,1,1,0,0\n"
    second = "5,2,9,1,12,2,0,1,1,8,1,5,0,4\n"

    def test_weighted_rates_and_unknown_bounds(self):
        weeks = read_csv(io.StringIO(self.header + self.first + self.second))
        result = aggregate(weeks)
        self.assertEqual(result["accuracy"], 0.2)
        self.assertEqual(result["weeks"], 2)
        self.assertEqual(result["groups"]["3"], [1, 2])
        self.assertEqual(result["candidates"]["3"],
                         {"hits": 1, "known": 2, "unknown": 8, "lower": 0.1, "upper": 0.9})
        self.assertEqual(result["candidates"]["4"]["unknown"], 2)

    def test_lower_and_upper_bracket_every_known_hit(self):
        # 星级分组与任务分组都要对上 totals：3/4 星共 10 首，daily/extra 各 5 首
        result = aggregate({"1-1": {**stats(10, 4), "groups": {
            "3": [2, 5], "4": [2, 5], "daily": [2, 5], "extra": [2, 5]}}})
        item = result["candidates"]["3"]
        self.assertEqual(item["lower"], 0.2)
        self.assertEqual(item["upper"], 0.7)
        self.assertLessEqual(item["lower"], item["hits"] / 10)
        self.assertGreaterEqual(item["upper"], item["hits"] / 10)

    def test_zero_samples_have_no_estimated_accuracy(self):
        result = aggregate({"12-1": stats(0, 0)})
        self.assertIsNone(result["accuracy"])
        self.assertIsNone(result["candidates"]["4"]["lower"])
        self.assertIsNone(result["candidates"]["4"]["upper"])
        self.assertIn("无样本", format_results(result))

    def test_ungrouped_weeks_only_feed_overall_counts(self):
        weeks = read_csv(io.StringIO(self.header + self.first + self.second))
        weeks["5-3"] = stats(4, 2)
        partial = aggregate(weeks)
        self.assertEqual(partial["grouped"], 10)
        self.assertEqual(partial["candidates"]["3"]["unknown"], 12)
        self.assertIn("10/14", format_results(partial))

    def test_invalid_or_inconsistent_exports(self):
        for rows in (self.first * 2, self.first.replace("5,1,", "5,5,"),
                     self.first.replace("5,1,1,1", "5,1,1,2"),
                     self.first.replace("1,1,0,0\n", "0,1,0,0\n"),
                     self.first.replace("5,1,1,", "5,1,-1,"),
                     self.first.strip() + ",0"):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                read_csv(io.StringIO(self.header + rows))
        with self.assertRaises(ValueError):
            aggregate({})
        with self.assertRaises(ValueError):
            aggregate({"1-1": stats(2, 3)})
        with self.assertRaises(ValueError):
            aggregate({"1-1": stats()}, archived_trial={"bad": 1})

    def test_archived_trial_must_be_a_five_arm_partial_archive(self):
        weeks = {"1-1": stats()}
        legacy = {"daily": {"3": [0, 1], "4": [0, 1]},
                  "extra": {"3": [0, 3], "4": [0, 3]}, "unmatched": 0}
        with self.assertRaises(ValueError):
            aggregate(weeks, archived_trial=legacy)
        result = aggregate(weeks, archived_trial=full_trial(1))
        self.assertTrue(result["trial_includes_archive"])
        self.assertEqual(result["trial_days"], 1)


class FormatTests(unittest.TestCase):
    def test_ratio(self):
        self.assertEqual(ratio(1, 4), "1/4（25.00%）")
        self.assertEqual(ratio(0, 0), "无样本")

    def test_format_trial_ranks_only_when_every_arm_observed(self):
        self.assertIn("暂无可核对的完整对照日", format_trial(full_trial(0)))
        text = format_trial(full_trial(2))
        self.assertIn("纳入 2 个完整对照日", text)
        self.assertIn("仅供观察", text)

    def test_format_trial_reports_partial_and_unmatched(self):
        trial = full_trial(1)
        trial["partial"] = 3
        trial["unmatched"] = 5
        text = format_trial(trial)
        self.assertIn("3 首未纳入排名", text)
        self.assertIn("5 首无法核对", text)

    def test_format_results_fixed_star_bounds(self):
        result = aggregate({"1-1": {**stats(10, 4), "groups": {
            "3": [2, 5], "4": [2, 5], "daily": [2, 5], "extra": [2, 5]}}})
        text = format_results(result)
        self.assertIn("固定 3 星", text)
        self.assertIn("20.00% 至 70.00%", text)


if __name__ == "__main__":
    unittest.main()
