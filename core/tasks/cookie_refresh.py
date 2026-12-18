"""Cookie 自动续期（P6：先续期、验证通过后才写回）。

旧流程是「登录成功 → 立刻把新 Cookie 交给上层持久化」。问题在于登录返回
成功并不等于这组 Cookie 能用来跑合伙人任务：可能缺权限、可能被风控、
可能只拿到半个会话。写回去之后定时任务当天就全盘失效。

现在改成：登录 → 用**独立会话**跑一遍 ``CookieValidator.validate()`` →
通过才写回。不通过就保留原 Cookie，只发通知说明发生了什么。
"""
import os
from typing import Callable, Optional, Tuple

from core.utils.auth import AuthService
from core.utils.errors import RETRYABLE, classify
from core.utils.logger import Logger, redact
from core.utils.notification import NotificationService

#: 允许自动重试一次的分类（网络类）。其余类别重试没有意义。
_MAX_ATTEMPTS = 2


class CookieRefreshTask:
    def __init__(self, logger: Logger,
                 notifier: Optional[NotificationService] = None,
                 on_cookie_refreshed: Optional[Callable[[str, str], None]] = None,
                 auth_service: Optional[AuthService] = None):
        """
        Cookie 刷新任务（桌面版改造：去除远端回写）。

        :param on_cookie_refreshed: 刷新成功后的回调，签名为 (music_u, csrf)。
            **只有新 Cookie 通过校验后才会被调用**。由上层（如
            app/cookie_store.CookieStore）负责把新 Cookie 写入本地存储，
            core/ 层不依赖 app/ 层的具体实现。
        :param auth_service: 可注入（测试用），默认自建一个。
        """
        self.logger = logger
        self.notifier = notifier
        self.on_cookie_refreshed = on_cookie_refreshed
        self.auth_service = auth_service if auth_service is not None else AuthService(logger)

    # ------------------------------------------------------------------
    # 通知
    # ------------------------------------------------------------------
    def _notify(self, subject: str, content: str, action: str = "") -> None:
        """发通知。开关语义不变：``notifier`` 为 None 时不发。"""
        if not self.notifier:
            return
        try:
            self.notifier.send_notification(subject, redact(content), action=redact(action))
        except Exception as notify_err:
            self.logger.error(f"发送通知失败: {str(notify_err)}")

    def _notify_failure(self, category: str, label: str, hint: str, detail: str) -> None:
        """失败通知：带上错误类别、原文与下一步建议。"""
        self._notify(
            "网易云音乐合伙人 - 自动登录失败",
            f"{detail}\n\n分类：{label}",
            action=hint,
        )

    # ------------------------------------------------------------------
    # 单次尝试
    # ------------------------------------------------------------------
    def _login_once(self, phone: str, password: Optional[str],
                    md5_password: Optional[str]) -> Tuple[bool, Optional[dict], Optional[Exception]]:
        try:
            success, cookies = self.auth_service.login(
                phone=phone,
                password=password if not md5_password else None,
                md5_password=md5_password,
            )
            return bool(success and cookies), cookies, None
        except Exception as exc:
            return False, None, exc

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def execute(self) -> bool:
        """执行 Cookie 续期。返回是否成功写回了新 Cookie。"""
        try:
            self.logger.info("开始执行Cookie刷新任务")

            phone = os.environ.get("NETEASE_PHONE")
            password = os.environ.get("NETEASE_PASSWORD")
            md5_password = os.environ.get("NETEASE_MD5_PASSWORD")

            if not phone:
                self.logger.error("未设置手机号，无法执行自动登录")
                self._notify(
                    "网易云音乐合伙人 - 自动登录失败",
                    "未设置手机号，请检查NETEASE_PHONE环境变量",
                )
                return False

            if not md5_password and not password:
                self.logger.error("未设置密码，无法执行自动登录")
                self._notify(
                    "网易云音乐合伙人 - 自动登录失败",
                    "未设置密码，请检查NETEASE_MD5_PASSWORD或NETEASE_PASSWORD环境变量",
                )
                return False

            # 登录 + 校验，网络类失败允许重试一次
            cookies: Optional[dict] = None
            validated = False
            validate_message = ""
            last_exc: Optional[Exception] = None
            category = label = hint = ""
            for attempt in range(1, _MAX_ATTEMPTS + 1):
                ok, cookies, last_exc = self._login_once(phone, password, md5_password)
                if not ok:
                    if last_exc is None:
                        self.logger.error("登录失败，无法获取新的Cookie")
                        self._notify(
                            "网易云音乐合伙人 - 自动登录失败",
                            "登录过程失败，请检查登录凭据是否正确",
                        )
                        return False
                    category, label, hint = classify(last_exc)
                    if category in RETRYABLE and attempt < _MAX_ATTEMPTS:
                        self.logger.warning(
                            f"登录遇到{label}，重试一次（第 {attempt}/{_MAX_ATTEMPTS} 次）")
                        continue
                    self.logger.error(f"登录异常（{label}）: {str(last_exc)}")
                    self._notify_failure(
                        category, label, hint, f"登录过程出错：{str(last_exc)}")
                    return False

                music_u = str(cookies.get("Cookie_MUSIC_U", "") or "")
                csrf = str(cookies.get("Cookie___csrf", "") or "")
                try:
                    validated, validate_message = self.auth_service.validate_new_cookies(
                        music_u, csrf)
                except Exception as exc:
                    validated, validate_message = False, f"新登录态校验异常: {str(exc)}"

                if validated:
                    break

                self.logger.error(f"新登录态未通过校验：{validate_message}")
                # 校验失败不写回、保留原 Cookie；网络类可以再登录一次试试
                category, label, hint = classify(Exception(validate_message))
                if category in RETRYABLE and attempt < _MAX_ATTEMPTS:
                    self.logger.warning(
                        f"校验遇到{label}，重试一次（第 {attempt}/{_MAX_ATTEMPTS} 次）")
                    continue
                self._notify(
                    "网易云音乐合伙人 - Cookie续期未生效",
                    f"新登录态未通过校验，已保留原 Cookie。\n\n原因：{validate_message}",
                    action="原 Cookie 仍会继续用于日常评分；"
                           "如果评分也开始失败，请到「账号」页重新扫码登录。",
                )
                return False

            if not validated or not cookies:
                return False

            music_u = str(cookies.get("Cookie_MUSIC_U", "") or "")
            csrf = str(cookies.get("Cookie___csrf", "") or "")

            # 只有校验通过才把新 Cookie 交给上层持久化
            if self.on_cookie_refreshed:
                try:
                    self.on_cookie_refreshed(music_u, csrf)
                except Exception as cb_err:
                    self.logger.error(f"Cookie 回调持久化失败: {str(cb_err)}")
                    self._notify(
                        "网易云音乐合伙人 - Cookie续期未生效",
                        f"新 Cookie 已通过校验，但写回本地失败：{str(cb_err)}",
                        action="请到「账号」页重新扫码登录。",
                    )
                    return False

            self.logger.info("Cookie 已续期并通过校验，已写回")
            self._notify(
                "网易云音乐合伙人 - Cookie更新成功",
                "已成功获取新的Cookie，并已通过校验后写回",
            )
            return True

        except Exception as e:
            category, label, hint = classify(e)
            error_message = f"Cookie刷新任务执行异常（{label}）: {str(e)}"
            self.logger.error(error_message)
            self._notify_failure(category, label, hint, f"Cookie 续期过程出错：{str(e)}")
            return False
