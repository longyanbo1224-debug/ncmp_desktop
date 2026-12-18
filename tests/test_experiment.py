"""五档随机对照实验纯函数的自检。

跑法：``python -m pytest tests/test_experiment.py -q``
"""
import unittest
from fractions import Fraction

from core.experiment import (ARMS, DAILY_SLOTS, EXTRA_PER_STAR, EXTRA_SLOTS,
                              FULL_DAY, TASKS, TRIAL_TAG, combine_trials,
                              complete_days, empty_trial, is_trial, leaders,
                              next_arm, overall, trial_counts, valid_slots,
                              valid_trial)
from core.utils.errors import TaskError

SALT = b"0123456789abcdef"
DATE = "2026-01-02"


def trial_entry(score, extra, ref="r"):
    """进度文件里的原始形态：``[ref, score, extra, TRIAL_TAG]``。"""
    return [ref, int(score), bool(extra), TRIAL_TAG]


def body(score, extra):
    """去掉 ref 的形态：``[score, extra, TRIAL_TAG]``。"""
    return [int(score), bool(extra), TRIAL_TAG]


class IsTrialTest(unittest.TestCase):
    def test_accepts_both_shapes(self):
        self.assertTrue(is_trial(trial_entry(3, False)))
        self.assertTrue(is_trial(body(4, True)))

    def test_rejects_plain_entries(self):
        self.assertFalse(is_trial(["r", 3, False]))
        self.assertFalse(is_trial(["r", 3, False, "v4"]))
        self.assertFalse(is_trial(["r", 3, False, "v5", 1]))


class ValidSlotsTest(unittest.TestCase):
    def test_empty_is_valid(self):
        self.assertTrue(valid_slots([]))

    def test_daily_one_each_is_valid(self):
        entries = [body(a, False) for a in ARMS]
        self.assertTrue(valid_slots(entries))

    def test_daily_duplicate_is_invalid(self):
        entries = [body("1", False), body("1", False)]
        self.assertFalse(valid_slots(entries))

    def test_daily_spread_more_than_one_is_invalid(self):
        # 某档已经用了两次、另一档还没用：差值 2 > 1
        entries = [body("1", False), body("1", False), body("2", False)]
        self.assertFalse(valid_slots(entries))

    def test_extra_boundary_three_per_arm(self):
        # 上游语义：同类任务里各档最多差 1，单档用满 3 只会让差值 > 1
        entries = [body("1", True)] * EXTRA_PER_STAR
        self.assertFalse(valid_slots(entries))
        # 每天额外每档 3 首：5 档齐了才合法
        full = [body(a, True) for a in ARMS for _ in range(EXTRA_PER_STAR)]
        self.assertTrue(valid_slots(full))
        # 去掉一档后差值 3 > 1
        self.assertFalse(valid_slots(full[:-EXTRA_PER_STAR]))

    def test_extra_full_day_is_valid(self):
        entries = [body(a, True) for a in ARMS for _ in range(EXTRA_PER_STAR)]
        self.assertTrue(valid_slots(entries))

    def test_plain_entries_are_ignored(self):
        self.assertTrue(valid_slots([["r", 1, False], ["r", 1, False], ["r", 1, False]]))


class NextArmTest(unittest.TestCase):
    def test_returns_int(self):
        arm = next_arm(SALT, DATE, {}, False)
        self.assertIsInstance(arm, int)
        self.assertIn(str(arm), ARMS)

    def test_daily_fills_every_arm_exactly_once(self):
        ratings = {}
        for _ in range(DAILY_SLOTS):
            arm = next_arm(SALT, DATE, ratings, False)
            self.assertIsInstance(arm, int)
            ref = f"d{len(ratings)}"
            ratings[ref] = trial_entry(arm, False, ref)
        self.assertEqual(sorted(int(v[1]) for v in ratings.values()), [1, 2, 3, 4, 5])

    def test_extra_fills_full_day_quota(self):
        ratings = {}
        for _ in range(EXTRA_SLOTS):
            arm = next_arm(SALT, DATE, ratings, True)
            ref = f"e{len(ratings)}"
            ratings[ref] = trial_entry(arm, True, ref)
        counts = {}
        for v in ratings.values():
            counts[int(v[1])] = counts.get(int(v[1]), 0) + 1
        self.assertEqual(counts, {arm: EXTRA_PER_STAR for arm in (1, 2, 3, 4, 5)})

    def test_balanced_at_every_step(self):
        ratings = {}
        for i in range(EXTRA_SLOTS):
            arm = next_arm(SALT, DATE, ratings, True)
            ref = f"e{i}"
            ratings[ref] = trial_entry(arm, True, ref)
            entries = [v[1:] for v in ratings.values()]
            self.assertTrue(valid_slots(entries), f"第 {i + 1} 首后槽位已失衡")

    def test_quota_exhausted_raises(self):
        ratings = {f"d{i}": trial_entry(int(a), False, f"d{i}")
                   for i, a in enumerate(ARMS)}
        with self.assertRaises(TaskError) as ctx:
            next_arm(SALT, DATE, ratings, False)
        self.assertIn("名额已满", str(ctx.exception))

    def test_deterministic_for_same_inputs(self):
        a = next_arm(SALT, DATE, {}, True)
        b = next_arm(SALT, DATE, {}, True)
        self.assertEqual(a, b)

    def test_salt_changes_order(self):
        seqs = set()
        for salt in (b"a" * 16, b"b" * 16, b"c" * 16, b"d" * 16,
                     b"e" * 16, b"f" * 16, b"g" * 16, b"h" * 16):
            ratings = {}
            order = []
            for _ in range(DAILY_SLOTS):
                arm = next_arm(salt, DATE, ratings, False)
                ref = f"d{len(ratings)}"
                ratings[ref] = trial_entry(arm, False, ref)
                order.append(arm)
            seqs.add(tuple(order))
        self.assertGreater(len(seqs), 1)


class TrialCountsTest(unittest.TestCase):
    def _full_day(self, day, extra):
        ratings = {}
        n = 0
        for arm in ARMS:
            for _ in range(EXTRA_PER_STAR if extra else 1):
                ref = f"{day}{'e' if extra else 'd'}{n}"
                ratings[ref] = trial_entry(int(arm), extra, ref)
                n += 1
        return ratings

    def test_no_trial_entries_returns_none(self):
        self.assertIsNone(trial_counts([{"ratings": {}}], None))

    def test_partial_day_counts_partial(self):
        ratings = {"a": trial_entry(3, False, "a")}
        result = trial_counts([{"ratings": ratings}], None)
        self.assertEqual(result["partial"], 1)
        self.assertEqual(result["unmatched"], 0)

    def test_complete_day_counts_every_arm(self):
        ratings = {**self._full_day("1", False), **self._full_day("1", True)}
        # matched 为 None：整天只记 unmatched，不逐档记命中（上游语义）
        result = trial_counts([{"ratings": ratings}], None)
        self.assertEqual(result["partial"], 0)
        self.assertEqual(result["unmatched"], DAILY_SLOTS + EXTRA_SLOTS)
        self.assertEqual(complete_days(result), 0)

    def test_matched_refs_add_hits(self):
        ratings = {**self._full_day("1", False), **self._full_day("1", True)}
        matched = set(list(ratings)[:2])
        result = trial_counts([{"ratings": ratings}], matched)
        self.assertEqual(result["unmatched"], 0)
        self.assertEqual(sum(v[0] for v in result["daily"].values()), 2)
        self.assertEqual(complete_days(result), 1)
        for arm in ARMS:
            self.assertEqual(result["daily"][arm][1], 1)
            self.assertEqual(result["extra"][arm][1], EXTRA_PER_STAR)


class CombineTrialsTest(unittest.TestCase):
    def test_all_none_is_none(self):
        self.assertIsNone(combine_trials(None, None))

    def test_legacy_without_partial_is_skipped(self):
        legacy = {"daily": {"3": [1, 2], "4": [0, 2]}, "extra": {"3": [1, 6], "4": [0, 6]},
                  "unmatched": 0}
        self.assertIsNone(combine_trials(legacy))

    def test_sum_of_two_trials(self):
        a, b = empty_trial(), empty_trial()
        a["daily"]["1"] = [1, 2]
        a["extra"]["5"] = [3, 6]
        a["unmatched"] = 20
        a["partial"] = 1
        b["daily"]["1"] = [2, 2]
        b["unmatched"] = 20
        total = combine_trials(None, a, b)
        self.assertEqual(total["daily"]["1"], [3, 4])
        self.assertEqual(total["extra"]["5"], [3, 6])
        self.assertEqual(total["unmatched"], 40)
        self.assertEqual(total["partial"], 1)


class ValidTrialTest(unittest.TestCase):
    def test_empty_trial_is_valid(self):
        self.assertTrue(valid_trial(empty_trial()))

    def test_legacy_two_arm_is_valid(self):
        legacy = {"daily": {"3": [0, 1], "4": [1, 1]},
                  "extra": {"3": [0, 3], "4": [3, 3]}, "unmatched": 0}
        self.assertTrue(valid_trial(legacy))

    def test_rejects_bad_shapes(self):
        self.assertFalse(valid_trial(None))
        self.assertFalse(valid_trial({"daily": {}, "extra": {}, "unmatched": 0, "partial": 0}))
        bad = empty_trial()
        bad["daily"]["1"] = [2, 1]  # hits > count
        self.assertFalse(valid_trial(bad))
        bad2 = empty_trial()
        bad2["unmatched"] = 1  # 不是整天
        self.assertFalse(valid_trial(bad2))


class OverallAndLeadersTest(unittest.TestCase):
    def test_overall_sums_tasks(self):
        t = empty_trial()
        t["daily"]["3"] = [1, 2]
        t["extra"]["3"] = [2, 6]
        self.assertEqual(overall(t)["3"], [3, 8])

    def test_leaders_empty_until_every_arm_observed(self):
        pairs = {arm: [0, 0] for arm in ARMS}
        pairs["1"] = [1, 1]
        self.assertEqual(leaders(pairs), [])

    def test_leaders_exact_fraction_ties(self):
        pairs = {arm: [0, 3] for arm in ARMS}
        pairs["1"] = [1, 3]
        pairs["2"] = [2, 6]  # 同样 1/3
        pairs["3"] = [2, 7]  # 略小于 1/3
        self.assertEqual(sorted(leaders(pairs)), ["1", "2"])

    def test_leaders_no_tie(self):
        pairs = {arm: [0, 10] for arm in ARMS}
        pairs["5"] = [9, 10]
        self.assertEqual(leaders(pairs), ["5"])

    def test_leaders_use_exact_fractions_not_floats(self):
        # 2/3 与 4/6 浮点上未必相等，Fraction 必须判定为并列
        pairs = {arm: [0, 6] for arm in ARMS}
        pairs["1"] = [2, 3]
        pairs["2"] = [4, 6]
        self.assertEqual(Fraction(2, 3), Fraction(4, 6))
        self.assertEqual(sorted(leaders(pairs)), ["1", "2"])


if __name__ == "__main__":
    unittest.main()
