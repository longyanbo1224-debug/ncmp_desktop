"""P5 只读诊断输出的测试。

重点验三件事：
1. ``_numbers`` 的取值边界（bool 不算数字、超界丢掉）；
2. ``_summary`` 在没有 salt 时绝不含 items，有 salt 时 id 必须是 sha256 脱敏；
3. ``render`` 的输出里永远不出现原始 Cookie 值。
"""
import unittest

from core import diagnostics
from core.diagnostics import _numbers, _object, _summary, _tasks, collect
from core.diagnostics_report import render


class NumbersBoundaryTest(unittest.TestCase):
    def test_only_bounded_int_and_float_are_kept(self):
        data = {
            "period": 3,
            "week": 2,
            "integral": 12.5,
            "tooBig": 10000001,
            "tooSmall": -10001,
            "atUpper": 10000000,
            "atLower": -10000,
        }
        result = _numbers(data, "period week integral tooBig tooSmall atUpper atLower")
        self.assertEqual(result, {"period": 3, "week": 2, "integral": 12.5,
                                  "atUpper": 10000000, "atLower": -10000})

    def test_bool_and_str_are_rejected(self):
        # bool 是 int 的子类，必须显式排除，否则 True 会以 1 的身份混进报告
        result = _numbers({"a": True, "b": False, "c": "12", "d": None}, "a b c d")
        self.assertEqual(result, {})

    def test_missing_keys_and_non_dict_are_safe(self):
        self.assertEqual(_numbers({"a": 1}, "a b"), {"a": 1})
        self.assertEqual(_numbers(None, "a"), {})
        self.assertEqual(_numbers("not a dict", "a"), {})


class SummaryTest(unittest.TestCase):
    def _rows(self):
        return {
            "period": 3,
            "week": 2,
            "integral": 40,
            "evaluation": {"evaluateCount": 20, "accurateRate": 0.5, "junk": "x"},
            "top3": [
                {"work": {"id": 123456789}, "score": 4, "avgScore": 3.5,
                 "scoreStats": {"1": 0, "2": 1, "3": 2, "4": 3, "5": 4}},
                {"work": {"id": 987654321}, "score": 5},
            ],
            "accurateWorks": [{"work": {"id": 111}, "avgScore": 4.0}],
        }

    def test_no_salt_means_no_items(self):
        summary = _summary(self._rows(), None)
        for key in ("top3", "accurateWorks"):
            self.assertIn(key, summary)
            self.assertNotIn("items", summary[key])
        self.assertEqual(summary["top3"]["count"], 2)
        self.assertEqual(summary["top3"]["withAverage"], 1)
        self.assertEqual(summary["top3"]["withDistribution"], 1)

    def test_only_whitelisted_evaluation_fields(self):
        summary = _summary(self._rows(), None)
        self.assertEqual(summary["evaluation"], {"evaluateCount": 20, "accurateRate": 0.5})

    def test_salt_hashes_ids_and_never_leaks_raw_id(self):
        summary = _summary(self._rows(), "pepper")
        items = summary["top3"]["items"]
        self.assertEqual(len(items), 2)
        refs = [item["ref"] for item in items]
        self.assertTrue(all(len(ref) == 32 for ref in refs))
        self.assertNotIn("123456789", str(summary))
        self.assertNotIn("987654321", str(summary))

    def test_salt_ref_is_stable_and_salt_dependent(self):
        a = _summary(self._rows(), "s1")["top3"]["items"][0]["ref"]
        b = _summary(self._rows(), "s1")["top3"]["items"][0]["ref"]
        c = _summary(self._rows(), "s2")["top3"]["items"][0]["ref"]
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_non_numeric_id_gets_no_ref(self):
        summary = _summary({"top3": [{"work": {"id": "abc"}}]}, "salt")
        self.assertNotIn("ref", summary["top3"]["items"][0])

    def test_other_lists_are_counted_only(self):
        data = {"recommendWorks": [1, 2, 3], "accurateWorks": [1]}
        summary = _summary(data, None)
        self.assertEqual(summary["otherLists"], {"recommendWorks": 3})


class TasksTest(unittest.TestCase):
    def test_structure_counts_without_content(self):
        rows = [
            {"work": {"supportExtraEvaTypes": [1, 2]}, "completed": True, "score": 4},
            {"work": {"supportExtraEvaTypes": [1, 2]}, "completed": False, "avgScore": 3.0},
            {"work": {}, "completed": False},
        ]
        result = _tasks(rows)
        self.assertEqual(result["rows"], 3)
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["dimensions"], {"1,2": 2, "unknown": 1})
        self.assertEqual(result["nonempty"], {"score": 1, "avgScore": 1})


class SessionCheckTest(unittest.TestCase):
    """登录态校验必须按原因分类，不能全塞进一个兜底桶。"""

    class _Validator:
        def __init__(self, outcome):
            self._outcome = outcome

        def validate(self):
            if isinstance(self._outcome, BaseException):
                raise self._outcome
            return self._outcome

    def _check(self, outcome, session=None, logger=None):
        # _session_check 是在函数体内 import 的，所以要打在源模块上
        from core.validators import cookie as cookie_module

        original = cookie_module.CookieValidator
        cookie_module.CookieValidator = lambda *a, **k: self._Validator(outcome)
        try:
            return diagnostics._session_check(session or object(), logger)
        finally:
            cookie_module.CookieValidator = original

    def test_ok(self):
        self.assertEqual(self._check((True, "Cookie有效")), "ok")

    def test_expired(self):
        self.assertEqual(self._check((False, "Cookie已失效或账号信息不完整")), "expired")

    def test_missing_cookie_counts_as_expired(self):
        self.assertEqual(self._check((False, "Cookie未正确设置")), "expired")

    def test_verification_required(self):
        self.assertEqual(self._check((False, "需要行为验证码 8821")), "verification_required")

    def test_no_partner_permission_is_its_own_bucket(self):
        self.assertEqual(self._check((False, "当前账号可能没有音乐合伙人权限")),
                         "no_partner_permission")

    def test_validator_exception_is_not_reported_as_cookie_problem(self):
        self.assertEqual(self._check(TimeoutError("boom")), "session_check_exception")

    def test_unrecognised_message_is_unknown_not_failed(self):
        self.assertEqual(self._check((False, "接口返回了看不懂的东西")), "session_check_unknown")


class RenderTest(unittest.TestCase):
    def test_render_has_title_time_and_sections(self):
        diag = {"queries": {"user": 200}, "user": {"integral": 120},
                "daily": {"count": 8, "completedCount": 3}}
        text = render(diag)
        self.assertIn("ncmp desktop 诊断信息（只读）", text)
        self.assertIn("生成时间:", text)
        self.assertIn("== 账号 ==", text)
        self.assertIn("== 每日任务 ==", text)
        self.assertIn("integral: 120", text)

    def test_render_never_contains_raw_cookie(self):
        diag = {"queries": {"user": 200},
                "user": {"integral": 1},
                "note": "MUSIC_U=SECRETVALUE123; __csrf=CSRFVALUE456"}
        text = render(diag)
        self.assertNotIn("SECRETVALUE123", text)
        self.assertNotIn("CSRFVALUE456", text)
        self.assertIn("MUSIC_U=***", text)

    def test_render_masks_phone_and_email(self):
        text = render({"user": {"integral": 1}, "note": "13800138000 a@b.com"})
        self.assertNotIn("13800138000", text)
        self.assertNotIn("a@b.com", text)

    def test_render_explains_error(self):
        text = render({"error": "expired_cookie"})
        self.assertIn("expired_cookie", text)
        self.assertIn("Cookie 已失效", text)

    def test_render_explains_each_new_error_bucket(self):
        for code in ("no_partner_permission", "session_check_exception",
                     "session_check_unknown", "network_error", "read_failed"):
            text = render({"error": code})
            self.assertIn(code, text)
            self.assertNotIn("未知错误", text, f"{code} 缺中文说明")

    def test_render_tolerates_non_dict(self):
        self.assertIn("invalid_report", render(None))


class CollectGuardTest(unittest.TestCase):
    def test_periods_are_validated(self):
        with self.assertRaises(ValueError):
            collect(object(), {}, None, periods=(1, 2, 3))
        with self.assertRaises(ValueError):
            collect(object(), {}, None, periods=(0,))
        with self.assertRaises(ValueError):
            collect(object(), {}, None, periods=(True,))

    def test_missing_cookie_returns_error(self):
        report = collect(object(), {}, None)
        self.assertEqual(report, {"error": "missing_cookie"})

    def test_object_helper(self):
        self.assertEqual(_object({"a": 1}), {"a": 1})
        self.assertEqual(_object([1]), {})
        self.assertEqual(_object(None), {})


if __name__ == "__main__":
    unittest.main()
