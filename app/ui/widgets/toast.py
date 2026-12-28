"""应用内通知气泡。

系统托盘气泡（``QSystemTrayIcon.showMessage``）长什么样由操作系统决定，
程序改不了——用户反馈"不够好看"就是这个原因。这里自己画一个右下角弹出的小窗，
配色、圆角、字号跟程序其他部分完全一致。

行为：
- 无边框、置顶、**不抢焦点**（弹出时不会打断你正在做的事）
- 默认 5 秒后自动淡出；可点一下气泡、或点「知道了」立刻关掉
- 多条通知向上堆叠，不会互相盖住
- 系统关掉窗口动画时不做淡入
"""
from __future__ import annotations

from typing import Callable, List, Optional

from PySide6.QtCore import (
    QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, QTimer,
)
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from app.ui import theme
from app.ui.icons import create_app_icon

_MARGIN = 16          # 距屏幕右下角的边距
_GAP = 10             # 气泡之间的间距
_WIDTH = 420
_TIMEOUT_MS = 5000
_FADE_MS = 160


class Toast(QWidget):
    """右下角的一条通知。"""

    #: 当前活着的通知，用来堆叠定位
    _active: List["Toast"] = []

    def __init__(self, title: str, body: str,
                 parent: Optional[QWidget] = None,
                 timeout_ms: int = _TIMEOUT_MS,
                 action: Optional[tuple[str, Callable[[], None]]] = None) -> None:
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        # 无边框窗口要开半透明背景，样式表里的圆角才会真正裁出来
        # （否则气泡是个直角方块，和界面的圆角风格对不上）
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName("toastPanel")
        self.setFixedWidth(_WIDTH)
        self.setCursor(Qt.PointingHandCursor)
        self._build(title, body, action)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._fade: Optional[QPropertyAnimation] = None
        self._timeout_ms = timeout_ms

    # ------------------------------------------------------------------
    def _build(self, title: str, body: str,
               action: Optional[tuple[str, Callable[[], None]]]) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.SP_4, theme.SP_3, theme.SP_4, theme.SP_3)
        row.setSpacing(theme.SP_3)

        icon = QLabel()
        icon.setFixedSize(22, 22)
        # 和窗口 / 托盘 / exe 用同一张品牌图，避免通知里还是旧音符
        icon.setPixmap(create_app_icon().pixmap(22, 22))
        row.addWidget(icon, 0, Qt.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title_label = QLabel(title)
        title_label.setObjectName("toastTitle")
        title_label.setWordWrap(True)
        text_col.addWidget(title_label)

        body_label = QLabel(body)
        body_label.setObjectName("toastBody")
        body_label.setWordWrap(True)
        text_col.addWidget(body_label)
        #: 长文本要按实际列宽重算高度（见 show_at_corner）
        self._body_label = body_label

        row.addLayout(text_col, 1)

        if action is not None:
            label, callback = action
            btn = QPushButton(label)
            btn.setObjectName("secondaryButton")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda: self._run_action(callback))
            row.addWidget(btn, 0, Qt.AlignBottom)

    def _run_action(self, callback: Callable[[], None]) -> None:
        self.dismiss()
        callback()

    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        """自己画圆角面板。

        半透明窗口下，样式表的背景色有时画不出来（表现为"透明、像没加载完"），
        这里直接绘制，不依赖样式表。
        """
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(QColor(theme.RULE), 1))
            painter.setBrush(QColor(theme.PANEL))
            painter.drawRoundedRect(rect, theme.R_PANEL, theme.R_PANEL)
        finally:
            painter.end()

    def show_at_corner(self) -> None:
        """放到屏幕右下角，已存在的通知依次往上叠。"""
        self.adjustSize()
        # QLabel 开了 wordWrap 之后，sizeHint 不会按实际列宽换算高度，
        # 长文本（例如 GitHub 同步的多条结果）会被裁掉只显示前几行。
        # 先 show 让布局把固定宽度分给各列，再按正文的**实际列宽**求所需高度。
        # show() 是幂等的，后面还会再调用一次；此时窗口还没定位，但同一轮
        # 事件循环内不会绘制，不会看到闪烁。
        self.show()
        label = getattr(self, "_body_label", None)
        if label is not None:
            needed = label.heightForWidth(label.width())
            if needed > label.height():
                label.setMinimumHeight(needed)
                self.adjustSize()
        geo = self._available_geometry()
        y = geo.bottom() - self.height() - _MARGIN
        for other in Toast._active:
            y -= other.height() + _GAP
        x = geo.right() - self.width() - _MARGIN
        self.move(QPoint(x, y))

        Toast._active.append(self)
        self.show()
        self.raise_()
        self._fade_in()
        self._timer.start(self._timeout_ms)

    @staticmethod
    def _available_geometry():
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return QApplication.primaryScreen().availableGeometry()
        return screen.availableGeometry()

    def _fade_in(self) -> None:
        if theme.reduced_motion():
            return
        try:
            self.setWindowOpacity(0.0)
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setDuration(_FADE_MS)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            # 动画被打断（例如同时最小化窗口）时可能停在半透明，
            # 结束后强制把不透明度拉满
            anim.finished.connect(lambda: self.setWindowOpacity(1.0))
            anim.start()
            self._fade = anim
        except Exception:
            self.setWindowOpacity(1.0)

    def dismiss(self) -> None:
        """立刻关掉并重排剩下的通知。"""
        self._timer.stop()
        try:
            if self in Toast._active:
                Toast._active.remove(self)
        except Exception:
            pass
        self.close()
        self.deleteLater()
        Toast._restack()

    @staticmethod
    def _restack() -> None:
        """剩下的通知重新贴回右下角，避免留下空档。"""
        geo = None
        try:
            screen = QGuiApplication.primaryScreen()
            geo = screen.availableGeometry() if screen else None
        except Exception:
            pass
        if geo is None:
            return
        y = geo.bottom() - _MARGIN
        for toast in reversed(Toast._active):
            y -= toast.height()
            try:
                toast.move(QPoint(
                    geo.right() - toast.width() - _MARGIN, y))
            except Exception:
                pass
            y -= _GAP

    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.dismiss()

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            if self in Toast._active:
                Toast._active.remove(self)
        except Exception:
            pass
        super().closeEvent(event)


def show(title: str, body: str, *, timeout_ms: int = _TIMEOUT_MS,
         action: Optional[tuple[str, Callable[[], None]]] = None) -> bool:
    """弹一条通知。失败返回 False，调用方可以降级到系统气泡。"""
    try:
        toast = Toast(title, body, timeout_ms=timeout_ms, action=action)
        toast.show_at_corner()
        return True
    except Exception:
        return False
