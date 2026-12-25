"""统一的消息框（无边框自定义样式）。

系统对话框（``QMessageBox``、原生 ``QDialog``）长的是 Windows 原生那一套：
Fusion 蓝 i / 黄三角图标、系统标题栏、系统按钮排布，跟程序别处脱节。
这里改成自绘对话框：

- 无边框：去掉系统标题栏，圆角面板自己画，和右下角 Toast 同一套
- 图标换成 Phosphor，按语义上色（成功绿 / 警告琥珀 / 失败红 / 提示品牌红）
- 标题 15px 半粗、正文 13px 次要色，按钮靠右、主按钮红底
- 尺寸固定下限，长文案正常折行，不再挤成一条
- 右上角关闭按钮 + Esc 都等于"取消"

新增对话框请走这里，不要直接 ``QMessageBox.information(...)``。
"""
from typing import List, Tuple

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QToolButton,
    QVBoxLayout, QWidget,
)

from app.ui import theme
from app.ui.icons import op_icon

_ICON_PX = 22

#: 对话框面板四周留出的透明边，给投影用（不能铺满整个窗口，否则投影没地方画）
SHADOW_MARGIN = 14

# 语义 → (Phosphor 图标名, 颜色)
_ICONS = {
    "info": ("ph.info", theme.BRAND),
    "success": ("ph.check-circle", theme.SUCCESS),
    "warning": ("ph.warning-circle", theme.RUNNING_TEXT),
    "error": ("ph.x-circle", theme.FAILED),
    "question": ("ph.question", theme.BRAND),
}


class FramelessDialog(QDialog):
    """去掉系统窗口框的圆角对话框基类。

    原生 ``QDialog`` 会带一圈 Windows 标题栏（图标＋标题＋最小化/关闭按钮），
    和界面的扁平圆角不是一套。这里改成无边框 + 半透明背景，圆角面板在
    ``paintEvent`` 里自绘（四周留 ``SHADOW_MARGIN`` 的透明边给投影用）。
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("framelessDialog")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._positioned = False
        # 和主卡同一层柔和投影：弹窗浮在页面上，没有投影会像"贴上去"的
        theme.apply_card_shadow(self, blur=26, dy=5, alpha=52)

    def showEvent(self, event) -> None:  # noqa: N802
        """首次显示时居中到父窗口——无边框窗口没有系统定位。"""
        super().showEvent(event)
        if not self._positioned:
            self._positioned = True
            self._center_over_parent()

    def _center_over_parent(self) -> None:
        """居中到父窗口正中。

        必须用**顶层窗口的全局坐标**：``parent.geometry()`` 在 parent 是子控件
        （比如 SettingsPage）时是相对父级的局部坐标，拿来挪顶层窗口会整块偏到
        左上角。``window().frameGeometry()`` 是全局坐标，子控件 parent 也对。
        """
        parent = self.parentWidget()
        window = parent.window() if parent is not None else None
        if window is not None:
            area = window.frameGeometry()
        else:
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                return
            area = screen.availableGeometry()
        center = area.center()
        self.move(center.x() - self.width() // 2,
                  center.y() - self.height() // 2)

    def paintEvent(self, event) -> None:  # noqa: N802
        """自绘圆角面板：四周留 SHADOW_MARGIN 的透明边给投影用。

        底色和描边对齐卡片：CARD_BORDER 细描边 + R_PANEL 圆角。
        """
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            m = SHADOW_MARGIN + 0.5
            rect = QRectF(self.rect()).adjusted(m, m, -m, -m)
            painter.setPen(QPen(QColor(theme.CARD_BORDER), 1))
            painter.setBrush(QColor(theme.PANEL))
            painter.drawRoundedRect(rect, theme.R_PANEL, theme.R_PANEL)
        finally:
            painter.end()

    def close_button(self) -> QToolButton:
        """右上角关闭按钮：和密码显隐的眼睛同一套 QToolButton 样式。"""
        btn = QToolButton(self)
        btn.setIcon(op_icon("ph.x", theme.MUTED))
        btn.setIconSize(QSize(14, 14))
        btn.setAutoRaise(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("关闭")
        btn.clicked.connect(self.reject)
        # 不抢焦点：否则弹窗一打开它就被焦点框套一圈红边，像被选中了
        btn.setFocusPolicy(Qt.NoFocus)
        return btn


class _MessageDialog(FramelessDialog):
    """应用内样式的消息框。``_result`` 是点下的按钮值。"""

    def __init__(self, parent: QWidget, kind: str, title: str, text: str,
                 buttons: List[Tuple[str, object]], default_value) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(420)
        self._result = default_value

        outer = QVBoxLayout(self)
        outer.setContentsMargins(
            theme.SP_5 + SHADOW_MARGIN, theme.SP_4 + SHADOW_MARGIN,
            theme.SP_5 + SHADOW_MARGIN, theme.SP_4 + SHADOW_MARGIN)
        outer.setSpacing(theme.SP_3)

        head = QHBoxLayout()
        head.setSpacing(theme.SP_2)
        icon = QLabel()
        icon.setFixedSize(_ICON_PX, _ICON_PX)
        name, color = _ICONS.get(kind, _ICONS["info"])
        try:
            icon.setPixmap(op_icon(name, color).pixmap(QSize(_ICON_PX, _ICON_PX)))
        except Exception:
            pass
        head.addWidget(icon, 0, Qt.AlignVCenter)

        heading = QLabel(title)
        heading.setObjectName("sectionHeading")
        heading.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        head.addWidget(heading, 1)
        head.addWidget(self.close_button(), 0, Qt.AlignVCenter)
        outer.addLayout(head)

        body = QLabel(text)
        body.setObjectName("subtitle")
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outer.addWidget(body)

        row = QHBoxLayout()
        row.setSpacing(theme.SP_2)
        row.addStretch(1)
        self._buttons: List[Tuple[QPushButton, object]] = []
        for label, value in buttons:
            button = QPushButton(label)
            button.setObjectName(
                "primaryButton" if value is not False else "secondaryButton")
            button.setMinimumWidth(84)
            button.clicked.connect(
                lambda _checked=False, v=value: self._finish(v))
            row.addWidget(button)
            self._buttons.append((button, value))
        outer.addLayout(row)

        for button, value in self._buttons:
            if value == default_value:
                # 只设默认按钮（回车触发），不抢焦点——否则红底按钮上会挂一圈
                # 深色焦点框，看起来像被选中了。
                button.setDefault(True)
                break

        # 焦点落在对话框本身，不落在任何按钮上（否则一打开就有一圈焦点框）
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()

    def reject(self) -> None:
        """Esc / 右上角关闭 = 取消：结果记为 False，不触发确认动作。"""
        self._finish(False)

    def _finish(self, value) -> None:
        self._result = value
        self.accept()


def _show(parent, kind: str, title: str, text: str,
          buttons: List[Tuple[str, object]], default_value) -> object:
    dialog = _MessageDialog(parent, kind, title, text, buttons, default_value)
    dialog.exec()
    return dialog._result


def info(parent: QWidget, title: str, text: str) -> None:
    """中性提示。"""
    _show(parent, "info", title, text, [("知道了", True)], True)


def success(parent: QWidget, title: str, text: str) -> None:
    """操作成功的确认。"""
    _show(parent, "success", title, text, [("知道了", True)], True)


def warn(parent: QWidget, title: str, text: str) -> None:
    """警告：能继续，但有东西不对劲。"""
    _show(parent, "warning", title, text, [("知道了", True)], True)


def error(parent: QWidget, title: str, text: str) -> None:
    """失败：这次操作没成。"""
    _show(parent, "error", title, text, [("知道了", True)], True)


def confirm(parent: QWidget, title: str, text: str,
            yes: str = "确定", no: str = "取消",
            default_no: bool = True) -> bool:
    """是/否确认。默认落在"否"上，避免误按回车执行破坏性操作。"""
    result = _show(parent, "question", title, text,
                   [(no, False), (yes, True)], default_no is False)
    return result is True
