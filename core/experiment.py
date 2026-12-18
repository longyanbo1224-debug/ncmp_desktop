"""Opt-in, daily randomized five-star comparison using only confirmed receipts."""

import hashlib
from collections import Counter
from fractions import Fraction

from core.utils.errors import TaskError

TASKS = ("daily", "extra")
ARMS = ("1", "2", "3", "4", "5")
TRIAL_TAG = "v5"
EXTRA_PER_STAR = 3
DAILY_SLOTS = len(ARMS)
EXTRA_SLOTS = EXTRA_PER_STAR * DAILY_SLOTS
FULL_DAY = {(int(arm), extra): EXTRA_PER_STAR if extra else 1
            for arm in ARMS for extra in (False, True)}


def _trial_pair(entry):
    """归一化实验条目 → ``(score, extra)``；非实验条目返回 ``None``。

    两种落盘形态都要认：
    - ``[score, extra, TRIAL_TAG]``（调用方已去掉 ref）
    - ``[ref, score, extra, TRIAL_TAG]``（进度文件里的原始条目）
    """
    try:
        if len(entry) == 4 and entry[3] == TRIAL_TAG:
            return int(entry[1]), bool(entry[2])
        if len(entry) == 3 and entry[2] == TRIAL_TAG:
            return int(entry[0]), bool(entry[1])
    except (TypeError, ValueError, IndexError):
        return None
    return None


def is_trial(entry):
    return _trial_pair(entry) is not None


def _counts(entries):
    pairs = (_trial_pair(e) for e in entries)
    return Counter(p for p in pairs if p is not None)


def valid_slots(entries):
    """Even a pending receipt must fit in the current five-work block."""
    counts = _counts(entries)
    for extra in (False, True):
        used = [counts[int(arm), extra] for arm in ARMS]
        if max(used) > (EXTRA_PER_STAR if extra else 1) or max(used) - min(used) > 1:
            return False
    return True


def next_arm(salt, date, ratings, extra):
    """Shuffle each block of five independently. Never redraw an unaccepted slot."""
    counts = _counts(ratings.values())
    eligible = [k for k in FULL_DAY if k[1] == extra and counts[k] < FULL_DAY[k]]
    if not eligible:
        raise TaskError("本日该类任务的五档对照名额已满，未重复提交。")

    # Random priorities are keyed by the private progress salt and local task date.
    # A new runner needs only the accepted counts, even if the work list changed.
    def priority(key):
        block = f"{TRIAL_TAG}/{date}/{int(extra)}/{counts[key]}/{key[0]}".encode()
        return counts[key], hashlib.blake2s(block, key=salt, digest_size=16).digest()

    return min(eligible, key=priority)[0]


def empty_trial():
    return {**{task: {arm: [0, 0] for arm in ARMS} for task in TASKS},
            "unmatched": 0, "partial": 0}


def trial_counts(days, matched):
    """Use the same mix of tasks for every star. Never count missing evidence as a miss."""
    result = empty_trial()
    enrolled = False
    for day in days:
        ratings = day.get("ratings") if isinstance(day, dict) else None
        if not isinstance(ratings, dict):
            continue
        entries = {k: v for k, v in ratings.items() if is_trial(v)}
        if not entries:
            continue
        enrolled = True
        if _counts(entries.values()) != FULL_DAY:
            result["partial"] += len(entries)
        elif matched is None:
            result["unmatched"] += len(entries)
        else:
            for key, entry in entries.items():
                pair = _trial_pair(entry)
                if pair is None:
                    continue
                score, extra = pair
                bucket = result["extra" if extra else "daily"][str(score)]
                bucket[0] += int(key in matched)
                bucket[1] += 1
    return result if enrolled else None


def combine_trials(*trials):
    total = None
    for trial in trials:
        # Retired 3/4 comparisons have neither partial-day counts nor five arms.
        if trial is None or "partial" not in trial:
            continue
        if total is None:
            total = empty_trial()
        for field in ("unmatched", "partial"):
            total[field] += trial[field]
        for task in TASKS:
            for arm in ARMS:
                hits, count = trial[task][arm]
                total[task][arm][0] += hits
                total[task][arm][1] += count
    return total


def valid_trial(trial):
    if not isinstance(trial, dict):
        return False
    legacy = "partial" not in trial
    arms = {"3", "4"} if legacy else set(ARMS)
    counters = {"unmatched"} if legacy else {"unmatched", "partial"}
    if set(trial) != set(TASKS) | counters:
        return False
    if any(type(trial[k]) is not int or trial[k] < 0 for k in counters):
        return False
    for task in TASKS:
        if not isinstance(trial[task], dict) or set(trial[task]) != arms:
            return False
        for pair in trial[task].values():
            if (not isinstance(pair, list) or len(pair) != 2
                    or not all(type(x) is int for x in pair) or not 0 <= pair[0] <= pair[1]):
                return False
    if legacy:
        return True
    days = complete_days(trial)
    return (trial["unmatched"] % (DAILY_SLOTS + EXTRA_SLOTS) == 0
            and all(trial["daily"][s][1] == days
                    and trial["extra"][s][1] == EXTRA_PER_STAR * days for s in ARMS))


def complete_days(trial):
    # Each verified day contributes exactly one daily work to each arm.
    return trial["daily"][ARMS[0]][1]


def overall(trial):
    return {arm: [sum(trial[task][arm][i] for task in TASKS) for i in (0, 1)]
            for arm in trial["daily"]}


def leaders(pairs):
    """All joint leaders, using exact fractions. No result until every arm is observed."""
    if not all(pairs[arm][1] for arm in ARMS):
        return []
    rates = {arm: Fraction(*pairs[arm]) for arm in ARMS}
    best = max(rates.values())
    return [arm for arm, value in rates.items() if value == best]
