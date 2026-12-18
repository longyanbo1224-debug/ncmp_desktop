"""更新检查的测试。

重点是两条容易出错的地方：
1. **时间戳只在该写的时候写**——网络不通就写，会把后面 24 小时一起锁死，
   用户就再也收不到新版提醒了（这个 bug 手机端犯过）。
2. 通道 2（releases/latest 的 302 跳转）取 tag 必须只认 v 开头的最后一段，
   停在 /latest 或跳到别处时得判成「此路不通」，不能当成版本号去比。
"""
from __future__ import annotations

import unittest
from unittest import mock

from app import update_check
from app.update_check import CheckResult, UpdateChecker, fetch_latest
from app.version import is_newer, parse_version


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, url=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.url = url

    def json(self):
        return self._payload


class FetchLatestTest(unittest.TestCase):
    """两条通道的选路逻辑。"""

    def test_api_ok_returns_tag_and_url(self):
        api = _FakeResponse(payload={"tag_name": "v1.9.9", "html_url": "https://x/tag/v1.9.9"})
        with mock.patch.object(update_check.requests, "get", return_value=api) as get:
            result = fetch_latest()
        self.assertEqual(result, CheckResult(True, "v1.9.9", "https://x/tag/v1.9.9"))
        self.assertEqual(get.call_count, 1, "API 通了就不该再去试网页通道")

    def test_api_404_falls_back_to_web_redirect(self):
        web = _FakeResponse(url="https://github.com/o/r/releases/tag/v2.0.0")
        responses = [_FakeResponse(status_code=404), web]

        with mock.patch.object(update_check.requests, "get",
                               side_effect=responses) as get:
            result = fetch_latest()
        self.assertTrue(result.reachable)
        self.assertEqual(result.tag, "v2.0.0")
        self.assertEqual(get.call_count, 2)

    def test_api_network_error_falls_back_to_web_redirect(self):
        web = _FakeResponse(url="https://github.com/o/r/releases/tag/v2.0.0")
        with mock.patch.object(
            update_check.requests, "get",
            side_effect=[OSError("connection reset"), web],
        ):
            result = fetch_latest()
        self.assertTrue(result.reachable)
        self.assertEqual(result.tag, "v2.0.0")

    def test_both_channels_down_is_unreachable(self):
        with mock.patch.object(
            update_check.requests, "get",
            side_effect=OSError("network is unreachable"),
        ):
            result = fetch_latest()
        self.assertEqual(result, CheckResult(False))
        self.assertFalse(result.reachable)

    def test_web_stuck_on_latest_is_not_a_version(self):
        """没跳转（停在 /latest）时最后一段是 latest，不能当成 tag。"""
        web = _FakeResponse(url="https://github.com/o/r/releases/latest")
        with mock.patch.object(
            update_check.requests, "get",
            side_effect=[_FakeResponse(status_code=500), web],
        ):
            result = fetch_latest()
        self.assertFalse(result.reachable)

    def test_web_redirect_to_non_tag_path_is_rejected(self):
        """跳到登录页之类的地方，最后一段不带 v，不能当版本号。"""
        web = _FakeResponse(url="https://github.com/login?return_to=%2Freleases")
        with mock.patch.object(
            update_check.requests, "get",
            side_effect=[_FakeResponse(status_code=500), web],
        ):
            result = fetch_latest()
        self.assertFalse(result.reachable)

    def test_api_empty_tag_name_falls_through(self):
        web = _FakeResponse(url="https://github.com/o/r/releases/tag/v2.0.0")
        with mock.patch.object(
            update_check.requests, "get",
            side_effect=[_FakeResponse(payload={"tag_name": "  "}), web],
        ):
            result = fetch_latest()
        self.assertEqual(result.tag, "v2.0.0")


class TimestampTest(unittest.TestCase):
    """时间戳只在连上远端后写——这是整个节流机制的关键。"""

    def _run(self, result, force=True):
        signals = {"checked": [], "failed": 0, "uptodate": 0}
        checker = UpdateChecker(force=force)
        checker.checked.connect(lambda *a: signals["checked"].append(a))
        checker.failed.connect(lambda: signals.__setitem__("failed", signals["failed"] + 1))
        checker.uptodate.connect(lambda: signals.__setitem__("uptodate", signals["uptodate"] + 1))
        with mock.patch.object(update_check, "fetch_latest", return_value=result), \
                mock.patch.object(update_check, "_mark_checked") as mark, \
                mock.patch.object(update_check, "_should_check", return_value=True):
            checker.run()
        return signals, mark

    def test_unreachable_does_not_mark_checked(self):
        """网络不通不写时间戳，否则一次抖动锁死 24 小时。"""
        signals, mark = self._run(CheckResult(False))
        mark.assert_not_called()
        self.assertEqual(signals["failed"], 1)
        self.assertEqual(signals["checked"], [])

    def test_reachable_marks_checked(self):
        signals, mark = self._run(CheckResult(True, "v1.0.0", "u"))
        mark.assert_called_once()
        self.assertEqual(signals["uptodate"], 1)
        self.assertEqual(signals["checked"], [(False, "v1.0.0", "u")])

    def test_newer_version_emits_update(self):
        signals, mark = self._run(CheckResult(True, "v99.0.0", "https://x"))
        mark.assert_called_once()
        self.assertEqual(signals["checked"], [(True, "v99.0.0", "https://x")])
        self.assertEqual(signals["uptodate"], 0)

    def test_throttled_auto_check_does_nothing(self):
        """非手动且未满 24 小时：直接返回，一次请求都不该发。"""
        checker = UpdateChecker(force=False)
        with mock.patch.object(update_check, "_should_check", return_value=False), \
                mock.patch.object(update_check, "fetch_latest") as fetch:
            checker.run()
        fetch.assert_not_called()


class VersionCompareTest(unittest.TestCase):
    """版本号比较仍按 app/version.py 的规则（手机端同一套）。"""

    def test_parse_strips_v_and_suffix(self):
        self.assertEqual(parse_version("v1.2.8"), (1, 2, 8))
        self.assertEqual(parse_version("1.2.0-beta"), (1, 2, 0))

    def test_newer_and_not_newer(self):
        self.assertTrue(is_newer("v99.0.0", "1.2.8"))
        self.assertFalse(is_newer("v1.2.7", "1.2.8"))
        self.assertFalse(is_newer("v1.2.8", "1.2.8"))

    def test_unparsable_is_never_newer(self):
        self.assertFalse(is_newer("latest", "1.2.8"))
        self.assertFalse(is_newer("", "1.2.8"))


if __name__ == "__main__":
    unittest.main()
