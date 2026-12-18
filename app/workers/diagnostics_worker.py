"""只读诊断采集（放后台线程，不冻界面）。

设置页的「复制诊断信息」要连着发好几次只读请求，放在按钮槽里会把界面冻住。
这里只做采集与脱敏渲染，**不落盘**：原始响应、会话 Cookie、密码、token
都不会离开这个线程，输出文本里也只有数字、期号和 sha256 摘要后的 id。

:signal done: ``(是否成功, 诊断文本或失败说明)``
"""
from PySide6.QtCore import QThread, Signal


class DiagnosticsWorker(QThread):
    """采集一份脱敏诊断报告。"""

    done = Signal(bool, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # 盐值在主线程生成一次，保证同一个会话里 id 摘要稳定、跨会话不可反推
        import secrets
        self._salt = secrets.token_hex(16)

    def run(self) -> None:  # noqa: D401
        try:
            from app.cookie_store import CookieStore
            music_u, csrf, _ = CookieStore().load()
        except Exception as e:
            self.done.emit(False, f"读取 Cookie 失败：{e}")
            return

        if not (music_u and csrf):
            self.done.emit(False, "未配置 Cookie，请先登录。")
            return

        try:
            import requests
            from core.diagnostics import collect
            from core.diagnostics_report import render
            from core.utils.config import Config
            from core.utils.logger import Logger

            session = requests.Session()
            session.cookies.set("MUSIC_U", music_u)
            session.cookies.set("__csrf", csrf)

            diag = collect(session, Config(), Logger(), salt=self._salt)
            self.done.emit(True, render(diag))
        except Exception as e:
            self.done.emit(False, f"采集诊断信息失败：{e}")
