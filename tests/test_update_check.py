"""更新检查的测试。

重点是两条容易出错的地方：
1. **时间戳只在该写的时候写**——网络不通就写，会把后面 24 小时一起锁死，
   用户就再也收不到新版提醒了（这个 bug 手机端犯过）。
2. 通道 2（releases/latest 的 302 跳转）取 tag 必须只认 v 开头的最后一段，
   停在 /latest 或跳到别处时得判成「此路不通」，不能当成版本号去比。
"""
from __future__ import annotations

import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from app import update_check
from app.app_config import AppConfig
from app.ui import main_window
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


class PromptPersistenceTest(unittest.TestCase):
    """更新提醒的两个 key 必须真的落盘。

    这是 v1.2.8 的漏项：AppConfig.set()/load() 只认 DEFAULTS 里的 key，
    key 不在表里就被静默丢弃——"同一版本只提醒一次"和 24 小时节流一起失效，
    表现就是每次点「检查更新」都会弹窗。
    """

    def test_prompt_keys_survive_reload(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cfg = AppConfig(path=path)
            cfg.set("last_update_prompt", "v1.2.9")
            cfg.set("last_update_check", "2026-01-01T00:00:00")
            self.assertTrue(cfg.save())

            again = AppConfig(path=path)
            self.assertEqual(again.get("last_update_prompt"), "v1.2.9")
            self.assertEqual(again.get("last_update_check"), "2026-01-01T00:00:00")

    def test_mark_checked_throttles_next_auto_check(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("app.app_config._default_config_path",
                           return_value=Path(d) / "config.json"):
            self.assertTrue(update_check._should_check(), "没查过就该查")
            update_check._mark_checked()
            self.assertFalse(update_check._should_check(), "刚查过应被 24 小时节流挡住")


class PopupGuardTest(unittest.TestCase):
    """「同一版本只自动提醒一次」只能挡自动检查，不能挡手动点的那一下。

    1.2.8 里这两个键写不进配置文件，所以两道判断从来没生效过——用户看到的现象
    是「每次点检查更新都弹窗」。修好持久化之后，必须保证手动点仍然每次都弹。
    """

    class _About:
        def set_update_available(self, *a):
            pass

        def set_check_status(self, s):
            pass

    class _Notify:
        def notify(self, *a):
            pass

    class _Window:
        _is_manual_update_check = main_window.MainWindow._is_manual_update_check

        def __init__(self, force):
            self._about = PopupGuardTest._About()
            self._notify = PopupGuardTest._Notify()
            self._update_checker = types.SimpleNamespace(_force=force)
            self._start_update = lambda v: None

        def isVisible(self):
            return True

    def _popped(self, force, prompted_version):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            cfg = AppConfig(path=path)
            cfg.set("last_update_prompt", prompted_version)
            cfg.save()
            with mock.patch("app.app_config._default_config_path", return_value=path), \
                    mock.patch.object(main_window.updater, "is_frozen", return_value=True), \
                    mock.patch.object(main_window.dialogs, "confirm",
                                      return_value=False) as confirm:
                main_window.MainWindow._on_update_checked(
                    self._Window(force), True, "v1.2.9", "https://x")
        return confirm.call_count

    def test_manual_check_pops_every_time(self):
        self.assertEqual(self._popped(True, "v1.2.9"), 1, "手动检查即使已提示过也要弹")
        self.assertEqual(self._popped(True, ""), 1)

    def test_auto_check_pops_once_per_version(self):
        self.assertEqual(self._popped(False, "v1.2.9"), 0, "自动检查同一版本只弹一次")
        self.assertEqual(self._popped(False, ""), 1)


class NotesTest(unittest.TestCase):
    """更新弹窗里的「更新了什么」简述。"""

    BODY = ("周结算核对改为读实验进度。\n"
            "\n"
            "## 修复\n"
            "\n"
            "- **周结算核对**：用当日记录的周次对上一周\n"
            "- **更新弹窗**：显示这次更新了什么\n")

    def test_summary_keeps_intro_and_item_titles(self):
        text = update_check.summarize_notes(self.BODY)
        self.assertTrue(text.startswith("周结算核对改为读实验进度"))
        self.assertIn("· 周结算核对", text)
        self.assertIn("· 更新弹窗", text)
        self.assertNotIn("*", text)
        self.assertNotIn("##", text)

    def test_summary_caps_the_list(self):
        body = "\n".join(f"- **第 {i} 项**：说明" for i in range(1, 9))
        text = update_check.summarize_notes(body, limit=6)
        self.assertIn("· 第 6 项", text)
        self.assertNotIn("第 7 项", text)
        self.assertIn("……等 8 项", text)

    def test_summary_handles_empty_body(self):
        for body in ("", "\r\n", None):
            with self.subTest(body=body):
                self.assertEqual(update_check.summarize_notes(body), "")

    def test_checker_keeps_notes_from_the_api_body(self):
        body = "- **修了什么**：说明"
        result = CheckResult(True, "v1.9.9", "https://x", body)
        checker = UpdateChecker(force=True)
        with mock.patch.object(update_check, "fetch_latest", return_value=result), \
                mock.patch.object(update_check, "_mark_checked"):
            checker.run()
        self.assertEqual(checker.notes, "· 修了什么")
        # 网页通道拿不到 body，弹窗里也就不显示「更新内容」这一段
        checker = UpdateChecker(force=True)
        with mock.patch.object(update_check, "fetch_latest",
                               return_value=CheckResult(True, "v1.9.9", "https://x")), \
                mock.patch.object(update_check, "_mark_checked"):
            checker.run()
        self.assertEqual(checker.notes, "")

    def test_update_dialog_shows_the_summary(self):
        class _Window:
            _is_manual_update_check = main_window.MainWindow._is_manual_update_check

            def __init__(self):
                self._about = PopupGuardTest._About()
                self._notify = PopupGuardTest._Notify()
                self._update_checker = types.SimpleNamespace(
                    _force=True, notes="· 周结算核对\n· 更新弹窗")
                self._start_update = lambda v: None

            def isVisible(self):
                return True

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            with mock.patch("app.app_config._default_config_path", return_value=path), \
                    mock.patch.object(main_window.updater, "is_frozen", return_value=False), \
                    mock.patch.object(main_window.dialogs, "confirm",
                                      return_value=False) as confirm:
                main_window.MainWindow._on_update_checked(
                    _Window(), True, "v1.3.0", "https://x")
        message = confirm.call_args.args[2]
        self.assertIn("更新内容：", message)
        self.assertIn("· 周结算核对", message)


if __name__ == "__main__":
    unittest.main()
