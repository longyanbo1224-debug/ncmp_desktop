"""P6 登录态「先续期、验证后写回」的测试。

用假 AuthService / 假 notifier，不碰网络。核心断言只有一条：
**没通过校验就不许写回**。
"""
import os
import unittest
from unittest import mock

import requests

from core.tasks.cookie_refresh import CookieRefreshTask


class _FakeLogger:
    def __init__(self):
        self.records = []

    def _add(self, level, message):
        self.records.append((level, str(message)))

    def debug(self, message):
        self._add("debug", message)

    def info(self, message):
        self._add("info", message)

    def warning(self, message):
        self._add("warning", message)

    def error(self, message):
        self._add("error", message)

    def texts(self):
        return [m for _, m in self.records]


class _FakeNotifier:
    def __init__(self):
        self.sent = []

    def send_notification(self, subject, content, level="info", facts=None, action=""):
        self.sent.append({"subject": subject, "content": content, "action": action})
        return True


class _FakeAuth:
    """假登录服务。

    :param results: 每次 login 调用返回的 (success, cookies) 或要抛的异常。
    :param valid: validate_new_cookies 依次返回的 (ok, message)。
    """

    def __init__(self, results=None, valid=None):
        self.results = list(results or [])
        self.valid = list(valid or [])
        self.login_calls = 0
        self.validate_calls = []

    def login(self, phone=None, password=None, md5_password=None):
        self.login_calls += 1
        item = self.results.pop(0) if self.results else (False, None)
        if isinstance(item, Exception):
            raise item
        return item

    def validate_new_cookies(self, music_u, csrf):
        self.validate_calls.append((music_u, csrf))
        item = self.valid.pop(0) if self.valid else (True, "Cookie有效")
        if isinstance(item, Exception):
            raise item
        return item


_COOKIES = {"Cookie_MUSIC_U": "NEW_MUSIC_U_VALUE",
            "Cookie___csrf": "NEW_CSRF_VALUE"}


def _make(auth, written):
    logger = _FakeLogger()
    notifier = _FakeNotifier()
    task = CookieRefreshTask(
        logger, notifier=notifier,
        on_cookie_refreshed=lambda m, c: written.append((m, c)),
        auth_service=auth,
    )
    return task, logger, notifier


class EnvTest(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {
            "NETEASE_PHONE": "13800138000",
            "NETEASE_PASSWORD": "pw",
            "NETEASE_MD5_PASSWORD": "",
        }, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)


class MissingCredentialTest(EnvTest):
    def test_missing_phone_returns_false_without_login(self):
        os.environ.pop("NETEASE_PHONE", None)
        auth, written = _FakeAuth([(True, _COOKIES)]), []
        task, logger, notifier = _make(auth, written)
        self.assertFalse(task.execute())
        self.assertEqual(auth.login_calls, 0)
        self.assertEqual(written, [])
        self.assertTrue(any("未设置手机号" in t for t in logger.texts()))

    def test_missing_password_returns_false_without_login(self):
        os.environ.pop("NETEASE_PASSWORD", None)
        os.environ.pop("NETEASE_MD5_PASSWORD", None)
        auth, written = _FakeAuth([(True, _COOKIES)]), []
        task, logger, notifier = _make(auth, written)
        self.assertFalse(task.execute())
        self.assertEqual(auth.login_calls, 0)
        self.assertEqual(written, [])
        self.assertTrue(any("未设置密码" in t for t in logger.texts()))


class WriteBackTest(EnvTest):
    def test_validated_then_written_back(self):
        auth, written = _FakeAuth([(True, _COOKIES)], [(True, "Cookie有效")]), []
        task, logger, notifier = _make(auth, written)
        self.assertTrue(task.execute())
        self.assertEqual(written, [("NEW_MUSIC_U_VALUE", "NEW_CSRF_VALUE")])
        self.assertEqual(auth.validate_calls, [("NEW_MUSIC_U_VALUE", "NEW_CSRF_VALUE")])
        self.assertTrue(any("已续期并通过校验，已写回" in t for t in logger.texts()))

    def test_validation_failure_keeps_original_cookie(self):
        auth = _FakeAuth([(True, _COOKIES)], [(False, "Cookie已失效或账号信息不完整")])
        written = []
        task, logger, notifier = _make(auth, written)
        self.assertFalse(task.execute())
        self.assertEqual(written, [], "校验失败绝不能写回")
        self.assertEqual(auth.login_calls, 1)
        joined = " ".join(t for t in logger.texts())
        self.assertIn("新登录态未通过校验", joined)
        self.assertTrue(notifier.sent)
        self.assertIn("已保留原 Cookie", notifier.sent[0]["content"])

    def test_login_failure_without_exception(self):
        auth, written = _FakeAuth([(False, None)]), []
        task, logger, notifier = _make(auth, written)
        self.assertFalse(task.execute())
        self.assertEqual(written, [])
        self.assertEqual(auth.validate_calls, [])

    def test_callback_failure_reports_and_returns_false(self):
        auth = _FakeAuth([(True, _COOKIES)], [(True, "Cookie有效")])
        logger, notifier = _FakeLogger(), _FakeNotifier()

        def boom(music_u, csrf):
            raise RuntimeError("写入 keyring 失败")

        task = CookieRefreshTask(logger, notifier=notifier,
                                 on_cookie_refreshed=boom, auth_service=auth)
        self.assertFalse(task.execute())
        self.assertTrue(any("回调持久化失败" in t for t in logger.texts()))
        self.assertIn("写回本地失败", notifier.sent[0]["content"])


class RetryTest(EnvTest):
    def test_network_failure_is_retried_once(self):
        auth = _FakeAuth(
            [requests.exceptions.ConnectionError("连接失败"), (True, _COOKIES)],
            [(True, "Cookie有效")],
        )
        written = []
        task, logger, notifier = _make(auth, written)
        self.assertTrue(task.execute())
        self.assertEqual(auth.login_calls, 2, "网络类失败应重试一次")
        self.assertEqual(written, [("NEW_MUSIC_U_VALUE", "NEW_CSRF_VALUE")])

    def test_non_network_failure_is_not_retried(self):
        auth = _FakeAuth([RuntimeError("需要登录"), (True, _COOKIES)])
        written = []
        task, logger, notifier = _make(auth, written)
        self.assertFalse(task.execute())
        self.assertEqual(auth.login_calls, 1, "Cookie 类失败不应重试")
        self.assertEqual(written, [])
        self.assertIn("分类：Cookie 失效", notifier.sent[0]["content"])

    def test_network_failure_twice_gives_up(self):
        auth = _FakeAuth([requests.exceptions.Timeout("超时"),
                          requests.exceptions.Timeout("超时")])
        written = []
        task, logger, notifier = _make(auth, written)
        self.assertFalse(task.execute())
        self.assertEqual(auth.login_calls, 2)
        self.assertEqual(written, [])
        self.assertIn("网络异常", notifier.sent[0]["content"])

    def test_network_validation_failure_retries_login(self):
        auth = _FakeAuth(
            [(True, _COOKIES), (True, _COOKIES)],
            [(False, "网络超时"), (True, "Cookie有效")],
        )
        written = []
        task, logger, notifier = _make(auth, written)
        self.assertTrue(task.execute())
        self.assertEqual(auth.login_calls, 2)
        self.assertEqual(written, [("NEW_MUSIC_U_VALUE", "NEW_CSRF_VALUE")])


class AuthServiceValidateTest(unittest.TestCase):
    """AuthService.validate_new_cookies 必须用独立会话，不能污染 self.session。"""

    def test_independent_session_and_result_passthrough(self):
        from core.utils import auth as auth_module

        service = object.__new__(auth_module.AuthService)
        service.logger = _FakeLogger()
        service.session = requests.Session()
        service.session.cookies.set("MUSIC_U", "OLD", domain=".music.163.com")

        seen = {}

        class _FakeValidator:
            def __init__(self, session, logger):
                seen["session"] = session

            def validate(self):
                return True, "Cookie有效"

        with mock.patch.object(auth_module, "requests") as fake_requests, \
                mock.patch("core.validators.cookie.CookieValidator", _FakeValidator):
            fake_requests.Session.return_value = requests.Session()
            ok, message = service.validate_new_cookies("NEW_U", "NEW_CSRF")

        self.assertTrue(ok)
        self.assertEqual(message, "Cookie有效")
        self.assertIsNot(seen["session"], service.session)
        self.assertEqual(service.session.cookies.get("MUSIC_U"), "OLD")
        self.assertEqual(seen["session"].cookies.get("MUSIC_U"), "NEW_U")
        self.assertEqual(seen["session"].cookies.get("__csrf"), "NEW_CSRF")

    def test_empty_values_rejected(self):
        from core.utils import auth as auth_module

        service = object.__new__(auth_module.AuthService)
        service.logger = _FakeLogger()
        self.assertEqual(service.validate_new_cookies("", "x")[0], False)
        self.assertEqual(service.validate_new_cookies("x", "")[0], False)


if __name__ == "__main__":
    unittest.main()
