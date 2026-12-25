"""密码/密钥输入框。

隐藏态下掩码圆点要小一个字号（QSS ``QLineEdit#pwdEdit[masked="true"]``），但
QLineEdit 的 placeholder 跟正文共用一个字体，会跟着缩成 8px，和别的输入框对不上。
所以 placeholder 不交给 QLineEdit 画，这里按正文号自绘一遍。

用法：设 objectName 为 ``pwdEdit``，用 ``set_hint`` 代替 ``setPlaceholderText``，
显隐切换时改动态属性 ``masked`` 并重新 polish（见 ``set_masked``）。
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import QLineEdit

from app.ui import theme

#: 界面字体的家族表（给自绘 placeholder 用——等宽字没有中文字形）
_HINT_FAMILIES = [f.strip().strip('"') for f in theme.FONT_UI.split(",")]


class PasswordEdit(QLineEdit):
    """带自绘 placeholder 的密码输入框。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hint = ""

    def set_hint(self, text: str) -> None:
        """设置提示文字（替代 setPlaceholderText，字号不跟掩码走）。"""
        self._hint = text or ""
        self.update()

    def set_masked(self, masked: bool) -> None:
        """切到隐藏态（小圆点）或明文态；字号由 QSS 的 ``[masked]`` 规则决定。"""
        self.setEchoMode(QLineEdit.Password if masked else QLineEdit.Normal)
        self.setProperty("masked", masked)
        self.style().unpolish(self)
        self.style().polish(self)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._hint or self.text():
            return
        p = QPainter(self)
        try:
            font = QFont()
            font.setFamilies(_HINT_FAMILIES)
            font.setPixelSize(theme.FS_BODY)
            p.setFont(font)
            p.setPen(self.palette().placeholderText().color())
            # 左边距同 QSS 的 padding（8）＋ 1px 边框；右侧让给输入框里的按钮（眼睛 / MD5）
            p.drawText(self.contentsRect().adjusted(11, 0, -self.textMargins().right() - 2, 0),
                       Qt.AlignLeft | Qt.AlignVCenter, self._hint)
        finally:
            p.end()
